"""Utiliser ses points (8.4) : réserver, confirmer, consommer à l'émission de la facture, rendre.

Le disponible est le solde moins les réservations actives ; le compte reste verrouillé pendant
qu'on réserve (13.5). La remise est écrite par la réception ou le point de vente ; ici, on ne
compte que des points. Ordre des verrous : l'addition ou le folio, puis le compte.
"""

import datetime
import secrets
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, mail, parameters, sms
from apps.pms.services import loyalty as hotel
from apps.pos.services import loyalty as dining
from apps.socle.services import customers, languages, money
from apps.socle.services import history as pieces

from ..models import LoyaltyAccount, LoyaltyHold, LoyaltyMovement
from . import loyalty, tastes, texting
from . import loyalty_program as programs

REDEEM = "loyalty_account.redeem"
Status, Kind, Proof = LoyaltyHold.Status, LoyaltyMovement.Kind, LoyaltyHold.Proof
Context = LoyaltyHold.Context
TARGETS = {Context.BILL: dining, Context.FOLIO: hotel}
# Le temps de confirmer ; ensuite, jusqu'à la facture et 24 heures au plus (14.2).
TO_CONFIRM = datetime.timedelta(minutes=15)
LIFE = datetime.timedelta(hours=24)
MAX_TRIES, MAX_CODES = 5, 3
SHOWN = 10


def _expired() -> Refused:
    return Refused(
        "La réservation de points a expiré : appliquez de nouveau la remise de fidélité.",
        code="RESERVATION_POINTS_EXPIREE",
    )


# Compter.


def active(account):
    return LoyaltyHold.objects.filter(
        account__in=loyalty.family(account), status=Status.HELD, expires_at__gt=timezone.now()
    )


def reserved(account) -> int:
    return active(account).aggregate(n=Sum("points", default=0))["n"]


def available(account) -> int:
    return loyalty.balance(account) - reserved(account)


def _unit(rules, currency) -> Decimal:
    """Valeur d'un point dans la devise de l'addition, sans arrondi."""
    if rules.currency == currency:
        return Decimal(rules.point_value)
    return Decimal(rules.point_value) * money.rate(rules.currency, currency)


def worth(points, unit, currency) -> Decimal:
    return money.quantize(points * unit, currency)


def most(left, unit, highest, currency) -> int:
    """Le plus de points utilisables ici : ni plus que le disponible, ni plus que la remise
    permise."""
    if unit <= 0 or highest <= 0:
        return 0
    points = min(left, int((highest / unit).to_integral_value(rounding=ROUND_FLOOR)))
    while points > 0 and worth(points, unit, currency) > highest:
        points -= 1
    return max(points, 0)


def _rules(establishment_id):
    """Les points gagnés restent dus après la fin du programme, là où l'hôtel y participe."""
    today = tastes.today(establishment_id)
    rules = programs.in_force(today)
    if rules is None:
        raise Refused("Le programme n'est pas ouvert.", code="PROGRAMME_FERME")
    if not programs.takes_part(establishment_id, today):
        raise Refused("Cet établissement ne participe pas au programme.", code="NON_PARTICIPANT")
    return rules


# Proposer.


def offer(establishment_id, context, ref, *, search="") -> dict:
    """Ce que cette addition ou ce folio permet, et les membres qui peuvent l'utiliser."""
    place = TARGETS[context].describe(ref, establishment_id)
    rules = _rules(establishment_id)
    code = place["currency"]
    unit = _unit(rules, code)
    if place["fixed_customer"]:
        rows = LoyaltyAccount.objects.filter(customer=place["customer_id"])
    elif len(search.strip()) >= 3:
        rows = loyalty.search(search)
    else:
        rows = LoyaltyAccount.objects.none()
    rows = rows.filter(status=LoyaltyAccount.Status.ACTIVE).select_related("customer")
    held = LoyaltyHold.objects.filter(pk=place["ref"]).first() if place["ref"] else None
    return {
        "currency": code,
        "payable": place["payable"],
        "fixed_customer": place["fixed_customer"],
        "hold": held,
        "members": []
        if held
        else [
            _member(row, rules, unit, place["highest"], code, establishment_id)
            for row in rows[:SHOWN]
        ],
    }


def _member(row, rules, unit, highest, code, establishment_id) -> dict:
    left = max(available(row), 0)
    points = most(left, unit, highest, code)
    return {
        "id": row.pk,
        "number": row.number,
        "customer": row.customer.display_name,
        "level": programs.level_name(programs.level(rules, row.level)),
        "available": left,
        "most": points,
        "worth": worth(points, unit, code),
        "point_value": unit,
        "mine": loyalty.own(row, current().user_id),
        "sends_code": bool(_ways(row, establishment_id)),
    }


# Réserver.


def hold(account_id, *, establishment_id, context, ref, points) -> LoyaltyHold:
    place = TARGETS[context].describe(ref, establishment_id)
    rules = _rules(establishment_id)
    if place["ref"]:
        raise Refused(
            "Une remise de fidélité est déjà inscrite ici.", code="REMISE_FIDELITE_PRESENTE"
        )
    if points <= 0:
        raise Refused("Donnez un nombre de points.", code="POINTS_INVALIDES")
    code = place["currency"]
    amount = worth(points, _unit(rules, code), code)
    with transaction.atomic():
        account = loyalty.locked(account_id)
        loyalty._not_mine(account)
        if account.status != LoyaltyAccount.Status.ACTIVE:
            raise Refused("Ce compte n'est pas actif.", code="COMPTE_CLOS")
        if place["fixed_customer"] and place["customer_id"] != account.customer_id:
            raise Refused(
                "Les points servent sur la note que le membre paie lui-même.",
                code="NOTE_D_UN_AUTRE_PAYEUR",
            )
        # Une demande recommencée remplace celle qui n'a pas été confirmée.
        LoyaltyHold.objects.filter(
            context=context, context_ref=ref, status=Status.HELD, confirmed_at=None
        ).update(status=Status.RELEASED, ended_at=timezone.now())
        if points > available(account):
            raise Refused("Le solde disponible ne suffit pas.", code="POINTS_INSUFFISANTS")
        if not amount or amount > place["highest"]:
            raise Refused(
                "La remise doit laisser quelque chose à payer sur la facture.",
                code="REMISE_INVALIDE",
            )
        row = LoyaltyHold.objects.create(
            account=account,
            establishment_id=establishment_id,
            context=context,
            context_ref=ref,
            points=points,
            amount=amount,
            currency=code,
            rule=rules,
            expires_at=timezone.now() + TO_CONFIRM,
            requested_by_id=current().user_id,
        )
        _changed(row, "hold", points=points, amount=str(amount), currency=code)
    return row


def _changed(row, action, **after) -> None:
    audit.record(f"loyalty_account.{action}", row.account, after=after)
    events.emit("crm.changed")


def _held(pk) -> LoyaltyHold:
    """Compte puis réservation, verrouillés ; la réservation tient encore."""
    account_id = LoyaltyHold.objects.values_list("account_id", flat=True).get(pk=pk)
    loyalty.locked(loyalty.holder(LoyaltyAccount.objects.get(pk=account_id)).pk)
    row = LoyaltyHold.objects.select_for_update().select_related("account").get(pk=pk)
    if row.status != Status.HELD or row.expires_at <= timezone.now():
        raise _expired()
    return row


# Confirmer : un code reçu par le membre, ou une pièce d'identité montrée.


def _digest(hold_id, code) -> str:
    return salted_hmac("nodinno.crm.points", f"{hold_id}:{code}", algorithm="sha256").hexdigest()


def _ways(account, establishment_id) -> list[tuple]:
    """Par SMS dès qu'un prestataire est réglé ; sinon par e-mail, qui se lit aussi au téléphone."""
    customer, found = account.customer, []
    phone, email = customers.phone_of(customer), customers.email_of(customer)
    name = parameters.get(texting.SENDER, establishment_id).strip()
    if phone and sms.ready() and texting.NAME.fullmatch(name):
        found.append(("sms", phone, name))
    if email:
        found.append(("email", email, ""))
    return found


def send_code(pk) -> str:
    """Envoie un code au membre ; renvoie par où. Ce n'est pas un message commercial (5.3)."""
    with transaction.atomic():
        row = _held(pk)
        if row.codes_sent >= MAX_CODES:
            raise Refused(
                "Trop de codes envoyés : demandez une pièce d'identité.", code="TROP_DE_CODES"
            )
        account = loyalty.holder(row.account)
        ways = _ways(account, row.establishment_id)
        if not ways:
            raise Refused(
                "Ce membre n'a ni e-mail ni téléphone joignable : demandez une pièce d'identité.",
                code="CONTACT_INJOIGNABLE",
            )
        code = f"{secrets.randbelow(1_000_000):06d}"
        row.code_hash, row.tries = _digest(row.pk, code), 0
        row.codes_sent += 1
        row.save()
        way, address, sender = ways[0]
        house = Establishment.objects.get(pk=row.establishment_id)
        language = languages.of(account.customer, house)
        value = f"{row.amount.normalize():f} {row.currency}"
        said = languages.say(
            language,
            f"Code {code} pour utiliser {row.points} points, soit {value} de remise.",
            f"Code {code} to use {row.points} points, a discount of {value}.",
        )
        if way == "sms":
            text = sms.Text(address, sender, f"{house.name} : {said}", str(row.pk))
            transaction.on_commit(lambda: sms.answer(text))
        else:
            warning = languages.say(
                language,
                "Donnez-le seulement à la personne qui vous sert. Si vous n'avez rien demandé, "
                "ne répondez pas : aucun point ne sera utilisé.",
                "Give it only to the person serving you. If you did not ask for it, do not "
                "reply: no points will be used.",
            )
            subject = languages.say(language, "votre code", "your code")
            mail.message(
                address,
                f"{programs.one().name} : {subject}",
                f"{said}\n\n{warning}\n\n{house.name}\n",
            )
        _changed(row, "code", way=way)
    return way


def _check(row, code) -> None:
    """Un essai manqué reste compté : à appeler par `TenantAPIView.counted`."""
    if not row.code_hash or row.tries >= MAX_TRIES:
        raise Refused("Demandez un nouveau code.", code="CODE_EXPIRE")
    if not constant_time_compare(row.code_hash, _digest(row.pk, (code or "").strip())):
        row.tries += 1
        row.save(update_fields=["tries", "updated_at"])
        raise Refused("Ce code n'est pas le bon.", code="CODE_INVALIDE")


def verify(pk, *, proof, code="") -> None:
    """La preuve d'abord, seule : la remise s'écrit ensuite, tout ou rien."""
    row = _held(pk)
    if row.confirmed_at:
        raise Refused("Cette remise est déjà confirmée.", code="REMISE_FIDELITE_PRESENTE")
    if proof == Proof.CODE:
        _check(row, code)


def confirm(pk, *, proof, actor=None) -> LoyaltyHold:
    """Écrit la remise ; les points restent réservés jusqu'à la facture. Après `verify`."""
    known = LoyaltyHold.objects.select_related("account").get(pk=pk)
    account = loyalty.holder(known.account)
    with transaction.atomic():
        TARGETS[known.context].put(
            known.context_ref,
            actor=actor,
            ref=str(known.pk),
            points=known.points,
            amount=known.amount,
            customer_id=account.customer_id,
        )
        row = _held(pk)
        loyalty._not_mine(account)
        if row.confirmed_at:
            raise Refused("Cette remise est déjà confirmée.", code="REMISE_FIDELITE_PRESENTE")
        now = timezone.now()
        row.proof, row.confirmed_at, row.confirmed_by_id = proof, now, current().user_id
        row.expires_at, row.code_hash = now + LIFE, ""
        row.save()
        _changed(row, "redeem", points=row.points, amount=str(row.amount), proof=proof)
    return row


# Libérer.


def release(pk) -> LoyaltyHold:
    """L'opération est abandonnée : la remise s'en va, les points redeviennent disponibles."""
    row = LoyaltyHold.objects.get(pk=pk)
    with transaction.atomic():
        TARGETS[row.context].take_off(str(row.pk))
        dropped(str(row.pk))
    row.refresh_from_db()
    if row.status == Status.USED:
        raise Refused(
            "La facture est émise : ces points se rendent par un avoir.", code="POINTS_UTILISES"
        )
    return row


def dropped(ref) -> None:
    """La part qui portait la remise a changé ou disparu."""
    _end(ref, Status.RELEASED)


def _end(ref, status) -> bool:
    with transaction.atomic():
        row = LoyaltyHold.objects.select_for_update().filter(pk=ref, status=Status.HELD).first()
        if row is None:
            return False
        row.status, row.ended_at, row.code_hash = status, timezone.now(), ""
        row.save()
        _changed(row, "release", points=row.points, status=status)
    return True


def expire() -> int:
    """Une réservation échue rend sa remise : la facture n'est jamais émise avec elle."""
    rows = LoyaltyHold.objects.filter(status=Status.HELD, expires_at__lte=timezone.now())
    count = 0
    for pk, context in list(rows.order_by("expires_at").values_list("pk", "context")):
        with transaction.atomic():
            TARGETS[context].take_off(str(pk))
            count += _end(str(pk), Status.EXPIRED)
    return count


def drop_all(account) -> None:
    """Le compte s'efface : ses réservations aussi."""
    rows = LoyaltyHold.objects.filter(account__in=loyalty.family(account), status=Status.HELD)
    for row in rows:
        TARGETS[row.context].take_off(str(row.pk))
        _end(str(row.pk), Status.RELEASED)


def pending(establishment_id) -> list[str]:
    """10.2 : des points réservés empêchent de désactiver le module."""
    rows = LoyaltyHold.objects.filter(
        establishment=establishment_id, status=Status.HELD, expires_at__gt=timezone.now()
    )
    if rows.exists():
        return ["Des points de fidélité sont réservés : terminez ou retirez ces remises."]
    return []


# Consommer et rendre.


def consume(invoice) -> int:
    """Dans la transaction de l'émission : la remise écrite et les points partent ensemble."""
    known = LoyaltyHold.objects.filter(pk=invoice.loyalty_ref).first()
    if known is None:
        raise _expired()
    row = _held(known.pk)
    account = loyalty.locked(loyalty.holder(row.account).pk)
    if row.confirmed_at is None:
        raise _expired()
    if account.status != LoyaltyAccount.Status.ACTIVE:
        raise Refused("Ce compte de fidélité n'est plus actif.", code="COMPTE_CLOS")
    if invoice.customer_id != account.customer_id:
        raise Refused(
            "Avec une remise de fidélité, la facture est au nom du membre.",
            code="NOTE_D_UN_AUTRE_PAYEUR",
        )
    # Un avoir émis depuis la réservation a pu reprendre des points (RG-FID-04).
    if row.points > loyalty.balance(account):
        raise Refused("Le solde disponible ne suffit plus.", code="POINTS_INSUFFISANTS")
    row.status, row.ended_at = Status.USED, timezone.now()
    row.piece_ref = str(invoice.pk)
    row.save()
    loyalty.write(
        account,
        Kind.USED,
        -row.points,
        establishment_id=row.establishment_id,
        rule=row.rule,
        piece_ref=str(invoice.pk),
        reference=invoice.number,
        source_ref=str(row.pk),
    )
    return row.points


def on_credit(event) -> None:
    """Un avoir rend les points de la remise qu'il annule, au prorata (15.1)."""
    give_back(event.payload["invoice_id"])


def give_back(note_id) -> int:
    said = pieces.loyalty(note_id)
    if said is None:
        return 0
    used = LoyaltyMovement.objects.filter(kind=Kind.USED, source_ref=said["ref"]).first()
    if used is None:
        return 0
    with transaction.atomic():
        account = loyalty.locked(loyalty.holder(used.account).pk)
        if account.status == LoyaltyAccount.Status.CLOSED:
            return 0
        ratio = min(said["credited"] / said["amount"], Decimal(1))
        owed = int((-used.points * ratio).to_integral_value(rounding=ROUND_HALF_UP))
        given = LoyaltyMovement.objects.filter(kind=Kind.RETURNED, piece_ref=used.piece_ref)
        gap = owed - given.aggregate(n=Sum("points", default=0))["n"]
        if gap <= 0:
            return 0
        loyalty.write(
            account,
            Kind.RETURNED,
            gap,
            establishment_id=used.establishment_id,
            rule=used.rule,
            piece_ref=used.piece_ref,
            reference=said["number"],
            source_ref=str(note_id),
        )
    return gap


def upgrades_with(customer, establishment_id) -> str:
    """Le niveau qui donne droit à un surclassement ; vide pour les autres clients."""
    account = loyalty.of(customer)
    rules = programs.running(tastes.today(establishment_id))
    if account is None or rules is None or account.status != LoyaltyAccount.Status.ACTIVE:
        return ""
    level = programs.level(rules, account.level)
    return programs.level_name(level) if level.get("upgrade") else ""
