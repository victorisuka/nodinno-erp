"""Comptes de fidélité : adhésion, mouvements, niveaux, ajustements, expiration (section 8).

Le solde n'est jamais saisi ni gardé : c'est la somme des mouvements (K9, RG-FID-02). Les e-mails
envoyés d'ici ne contiennent aucune offre : ils ne demandent donc pas d'accord (5.3).
"""

import datetime
import secrets

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership, User
from apps.core.services import approvals, audit, domain_events, events, mail, notifications
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Customer
from apps.socle.services import customers, languages

from ..models import (
    CustomerFact,
    LoyaltyAccount,
    LoyaltyAdjustment,
    LoyaltyMovement,
    LoyaltyStep,
    Method,
)
from . import contacts, criteria, measures, tastes
from . import loyalty_program as programs

VIEW, CREATE, ADJUST, APPROVE = (
    f"loyalty_account.{action}" for action in ("view", "create", "adjust", "approve")
)
APPROVAL = "loyalty_adjustment"
Status, Kind, Reason = LoyaltyAccount.Status, LoyaltyMovement.Kind, LoyaltyStep.Reason
Adjustment = LoyaltyAdjustment.Status
METHODS = [Method.TABLET, Method.PAPER, Method.PHONE]
NOTICE = programs.NOTICE
MAX_POINTS = 1_000_000
# 15.3 : des ajustements répétés sur un même compte se signalent.
REPEATED, WITHIN = 3, datetime.timedelta(days=30)
BATCH = 200


def _changed(account, action, before=None, **after) -> None:
    audit.record(f"loyalty_account.{action}", account, before=before, after=after)
    events.emit("crm.changed")


# Lire un compte.


def of(customer) -> LoyaltyAccount | None:
    """Le compte ouvert de cette fiche."""
    return LoyaltyAccount.objects.filter(customer=customer).exclude(status=Status.CLOSED).first()


def holder(account) -> LoyaltyAccount:
    """Le compte qui porte aujourd'hui ces mouvements, après une fusion."""
    return account.merged_into or account


def locked(pk, version=None) -> LoyaltyAccount:
    row = LoyaltyAccount.objects.select_for_update().get(pk=pk)
    if version is not None and row.version != version:
        raise VersionConflict
    return row


def family(account) -> list:
    """Le compte et ceux réunis en lui."""
    absorbed = LoyaltyAccount.objects.filter(merged_into=account.pk)
    return [account.pk, *absorbed.values_list("pk", flat=True)]


def movements(account):
    return LoyaltyMovement.objects.filter(account__in=family(account))


def balance(account) -> int:
    return movements(account).aggregate(n=Coalesce(Sum("points"), 0))["n"]


def level_on(account, day) -> str:
    """Le niveau en vigueur ce jour-là."""
    steps = account.steps.order_by("-since", "-created_at")
    step = steps.filter(since__lte=day).first()
    return step.level if step else account.level


def progress(account, today) -> tuple[int, int]:
    """(nuits, points gagnés) sur douze mois glissants, depuis l'adhésion. Les nuits comptent même
    si une société les a payées."""
    since = measures.year_before(today)
    earned = (
        movements(account)
        .filter(kind__in=[Kind.EARNED, Kind.TAKEN_BACK], occurred_on__gt=since)
        .aggregate(n=Coalesce(Sum("points"), 0))["n"]
    )
    houses = programs.houses()
    stays = {}
    facts = CustomerFact.objects.filter(
        profile__customer=account.customer_id,
        kind=CustomerFact.Kind.STAY,
        done=True,
        ends_on__gt=since,
        ends_on__gte=account.joined_on,
    )
    for fact in facts:
        if any(
            row.establishment_id == fact.establishment_id
            and row.joined_on <= fact.ends_on
            and (row.left_on is None or fact.ends_on <= row.left_on)
            for row in houses
        ):
            # Deux chambres aux mêmes dates font un seul séjour.
            stays[fact.establishment_id, fact.starts_on, fact.ends_on] = fact.nights
    return sum(stays.values()), earned


def own(account, user_id) -> bool:
    """Le compte de cette personne : lien déclaré, ou même e-mail ou téléphone (RG-FID-07)."""
    if user_id is None:
        return False
    if account.staff_id == user_id:
        return True
    return account.customer_id is not None and is_self(account.customer, user_id)


def is_self(customer, user_id) -> bool:
    user = User.objects.filter(pk=user_id).first()
    mine = {v.lower() for v in (user.email, user.phone) if v} if user else set()
    return any(row.value.lower() in mine for row in contacts.of(customer))


def _not_mine(account) -> None:
    if own(account, current().user_id):
        raise Refused(
            "C'est votre propre compte : une autre personne doit s'en occuper.",
            code="COMPTE_PERSONNEL_INTERDIT",
        )


# Écrire.


def write(account, kind, points, **said) -> LoyaltyMovement:
    """Le seul chemin vers le grand livre ; le compte est déjà verrouillé."""
    today = said.pop("occurred_on", None) or tastes.today(
        said.get("establishment_id") or account.establishment_id
    )
    row = LoyaltyMovement.objects.create(
        account=account,
        kind=kind,
        points=points,
        occurred_on=today,
        author_id=current().user_id,
        **said,
    )
    # Une restitution corrige une utilisation : ce n'est pas une nouvelle visite.
    if points > 0 and kind != Kind.RETURNED or kind == Kind.USED:
        account.active_on, account.expiry_warned_on = max(account.active_on, today), None
        account.save(update_fields=["active_on", "expiry_warned_on", "updated_at"])
    events.emit("crm.changed")
    return row


def _set_level(account, key, today, reason) -> None:
    account.level, account.level_since, account.descent_warned_on = key, today, None
    rules = programs.in_force(today)
    account.review_on = _year_after(today) if programs.rank(rules, key) else None
    account.save()
    LoyaltyStep.objects.create(account=account, level=key, since=today, reason=reason)


def _year_after(day) -> datetime.date:
    return criteria.months_before(day, -12)


def _publish(account, rules, up) -> None:
    domain_events.publish(
        "crm.loyalty_level_changed",
        {
            "account_id": str(account.pk),
            "customer_id": str(account.customer_id),
            "level": programs.level_name(programs.level(rules, account.level)),
            "up": up,
        },
        producer="crm",
    )


def climb(account, today) -> bool:
    """La montée est immédiate ; elle ne fait jamais redescendre (8.2)."""
    rules = programs.running(today)
    if rules is None or account.status != Status.ACTIVE:
        return False
    found = programs.reached(rules, *progress(account, today))
    if found <= programs.rank(rules, account.level):
        return False
    _set_level(account, rules.levels[found]["key"], today, Reason.UP)
    _changed(account, "level", level=programs.level_name(rules.levels[found]))
    _publish(account, rules, True)
    _tell(account, _promoted, rules)
    return True


# Adhérer.


def eligible(customer) -> str:
    """Pourquoi cette fiche ne peut pas adhérer ; vide si elle le peut."""
    if customer.kind != Customer.Kind.PERSON:
        return "personne_seulement"
    if customer.status != Customer.Status.ACTIVE or customer.walk_in_establishment_id:
        return "fiche_inactive"
    if customers.is_minor(customer, timezone.localdate()):  # RG-PRF-06.
        return "mineur"
    return ""


WHY = {
    "personne_seulement": "Seule une personne adhère au programme, pas une société.",
    "fiche_inactive": "Cette fiche client ne peut pas adhérer.",
    "mineur": "Un mineur n'a pas de compte de fidélité.",
}


def _number() -> str:
    while True:
        found = f"{secrets.randbelow(90_000_000) + 10_000_000}"
        if not LoyaltyAccount.objects.filter(number=found).exists():
            return found


def enrol(customer_id, *, establishment_id, method, terms_number) -> LoyaltyAccount:
    """Adhésion libre et gratuite ; la version du règlement acceptée est gardée (RG-FID-01)."""
    from . import earnings

    today = tastes.today(establishment_id)
    with transaction.atomic():
        customer = customers.resolve(customer_id)
        reason = eligible(customer)
        if reason:
            raise Refused(WHY[reason], code="ADHESION_IMPOSSIBLE")
        rules = programs.running(today)
        if rules is None:
            raise Refused("Le programme n'est pas ouvert.", code="PROGRAMME_FERME")
        if not programs.takes_part(establishment_id, today):
            raise Refused(
                "Cet établissement ne participe pas au programme.", code="NON_PARTICIPANT"
            )
        if rules.number != terms_number:
            raise Refused(
                "Le règlement a changé : présentez la nouvelle version au client.",
                code="REGLEMENT_CHANGE",
            )
        if is_self(customer, current().user_id):
            raise Refused(
                "C'est votre propre fiche : une autre personne doit s'en occuper.",
                code="COMPTE_PERSONNEL_INTERDIT",
            )
        first = rules.levels[0]["key"]
        try:
            with transaction.atomic():
                account = LoyaltyAccount.objects.create(
                    customer=customer,
                    number=_number(),
                    joined_on=today,
                    establishment_id=establishment_id,
                    method=method,
                    collected_by_id=current().user_id,
                    terms=rules,
                    level=first,
                    level_since=today,
                    active_on=today,
                    told_notice=programs.one().notice,
                )
        except IntegrityError:
            raise Refused("Ce client est déjà membre.", code="DEJA_MEMBRE") from None
        LoyaltyStep.objects.create(account=account, level=first, since=today, reason=Reason.JOINED)
        _changed(account, "create", number=account.number, terms=rules.number, method=method)
        _tell(account, _welcome, rules)
        earnings.recent(customer, today - datetime.timedelta(days=7))
    account.refresh_from_db()
    return account


# Suspendre, clore, déclarer un salarié.


def set_status(pk, *, version, status, reason) -> LoyaltyAccount:
    """Suspendu : aucun gain ni utilisation. Clos : les points restants se perdent."""
    with transaction.atomic():
        row = locked(pk, version)
        _not_mine(row)
        allowed = {
            Status.ACTIVE: [Status.SUSPENDED],
            Status.SUSPENDED: [Status.ACTIVE],
            Status.CLOSED: [Status.ACTIVE, Status.SUSPENDED],
        }
        if row.status not in allowed[status]:
            raise Refused("Ce compte n'est plus dans cet état.", code="COMPTE_CLOS")
        if status != Status.ACTIVE:
            _nothing_held(row)
        before = row.status
        if status == Status.CLOSED:
            _close(row)
        else:
            row.status = status
        row.version += 1
        row.save()
        _changed(row, "status", {"status": before}, status=status, reason=reason)
    return row


def _nothing_held(row) -> None:
    from . import redemption

    if redemption.reserved(row):
        raise Refused(
            "Des points de ce compte sont réservés sur une note : retirez d'abord la remise.",
            code="POINTS_RESERVES",
        )


def _close(row) -> None:
    waiting = row.adjustments.filter(status=Adjustment.WAITING)
    if waiting.exists():
        approvals.cancel(APPROVAL, waiting.get().pk)
        waiting.update(status=Adjustment.DROPPED)
    left = balance(row)
    if left:
        write(row, Kind.CLOSED, -left, source_ref=str(row.pk))
    row.status, row.closed_at = Status.CLOSED, timezone.now()


def set_staff(pk, *, version, user_id) -> LoyaltyAccount:
    """Un responsable déclare que ce membre est un salarié, ou retire ce lien."""
    with transaction.atomic():
        row = locked(pk, version)
        _not_mine(row)
        row.staff_id, row.version = user_id, row.version + 1
        row.save()
        _changed(row, "staff", staff=user_id and str(user_id))
    return row


# Ajuster (RG-FID-06).


def adjust(pk, *, establishment_id, version, points, reason) -> LoyaltyAccount:
    reason = " ".join(reason.split())
    if not reason:
        raise Refused("Donnez le motif de l'ajustement.", code="MOTIF_OBLIGATOIRE")
    if not points or abs(points) > MAX_POINTS:
        raise Refused("Donnez un nombre de points.", code="POINTS_INVALIDES")
    today = tastes.today(establishment_id)
    with transaction.atomic():
        row = locked(pk, version)
        _not_mine(row)
        _may_change(row, points)
        if row.adjustments.filter(status=Adjustment.WAITING).exists():
            raise Refused("Un ajustement attend déjà un accord.", code="AJUSTEMENT_EN_ATTENTE")
        rules = programs.in_force(today) or programs.last()
        waits = abs(points) > rules.approval_over
        made = LoyaltyAdjustment.objects.create(
            account=row,
            establishment_id=establishment_id,
            points=points,
            reason=reason,
            status=Adjustment.WAITING if waits else Adjustment.GRANTED,
            requested_by_id=current().user_id,
        )
        row.version += 1
        row.save(update_fields=["version", "updated_at"])
        _changed(row, "adjust", points=points, waits=waits)
        if waits:
            approvals.submit(
                APPROVAL,
                establishment_id=establishment_id,
                object_id=made.pk,
                reference=row.number,
                amount=abs(points),
                currency="",
                authors=[current().user_id, *([row.staff_id] if row.staff_id else [])],
            )
        else:
            _apply(row, made)
        _watch(row, made)
    return row


def _may_change(row, points) -> None:
    if row.status != Status.ACTIVE:
        raise Refused("Ce compte n'est pas actif.", code="COMPTE_CLOS")
    from . import redemption

    if points < 0 and redemption.available(row) + points < 0:
        raise Refused("Le solde ne couvre pas ce retrait.", code="POINTS_INSUFFISANTS")


def _apply(row, made) -> None:
    write(
        row,
        Kind.ADJUSTED,
        made.points,
        establishment_id=made.establishment_id,
        reason=made.reason,
        source_ref=str(made.pk),
    )


def _watch(row, made) -> None:
    since = timezone.now() - WITHIN
    if row.adjustments.filter(created_at__gt=since).count() == REPEATED:
        notifications.notify_holders(
            APPROVE, made.establishment_id, "loyalty.repeated", number=row.number, count=REPEATED
        )


def decided(approval) -> None:
    """Réponse du circuit, dans sa transaction."""
    made = LoyaltyAdjustment.objects.select_for_update().get(pk=approval.object_id)
    if made.status != Adjustment.WAITING:
        return
    row = locked(holder(made.account).pk)
    agreed = approval.status == approvals.Status.APPROVED
    if agreed:
        _not_mine(row)
        _may_change(row, made.points)
        _apply(row, made)
    made.status = Adjustment.GRANTED if agreed else Adjustment.REFUSED
    made.save(update_fields=["status", "updated_at"])
    _changed(row, "adjust_decided", points=made.points, agreed=agreed)


# Le temps qui passe.


def follow() -> int:
    """Chaque heure ; rejouable sans effet."""
    program = programs.one()
    today = timezone.localdate()
    rules = programs.running(today)
    if rules is None:
        return _announce(program, today) if program and program.notice else 0
    return (
        _start(rules, today)
        + _review(rules, today)
        + _expire(rules, today)
        + _announce(program, today)
    )


def _each(rows, act, *args) -> int:
    count = 0
    for pk in list(rows.order_by("pk").values_list("pk", flat=True)):
        with transaction.atomic():
            row = rows.select_for_update(skip_locked=True, of=("self",)).filter(pk=pk).first()
            count += bool(row and act(row, *args))
    return count


def _active():
    return LoyaltyAccount.objects.filter(status=Status.ACTIVE)


def _start(rules, today) -> int:
    """De nouvelles conditions entrent en vigueur : certains membres montent."""
    if rules.started_at:
        return 0
    count = _each(_active(), climb, today)
    rules.started_at = timezone.now()
    rules.save(update_fields=["started_at", "updated_at"])
    return count


def _review(rules, today) -> int:
    return _each(_active().filter(review_on__lte=today + NOTICE), _look, rules, today)


def _look(account, rules, today) -> bool:
    """À l'anniversaire du niveau : gardé, ou baissé après 60 jours de préavis (8.2)."""
    kept = programs.rank(rules, account.level)
    found = programs.reached(rules, *progress(account, today))
    if found >= kept:
        if account.review_on > today:
            return False
        # Encore mérité : un an de plus.
        account.review_on, account.descent_warned_on = _year_after(account.review_on), None
        account.save()
        return True
    if account.descent_warned_on is None:
        account.descent_warned_on = today
        account.save()
        _tell(account, _warned_descent, rules, max(account.review_on, today + NOTICE))
        return True
    if today < max(account.review_on, account.descent_warned_on + NOTICE):
        return False
    _set_level(account, rules.levels[found]["key"], today, Reason.DOWN)
    _changed(account, "level", level=programs.level_name(rules.levels[found]))
    _publish(account, rules, False)
    return True


def _expire(rules, today) -> int:
    limit = criteria.months_before(today + NOTICE, rules.expiry_months)
    return _each(_active().filter(active_on__lte=limit), _lapse, rules, today)


def expires_on(account, rules) -> datetime.date:
    return criteria.months_before(account.active_on, -rules.expiry_months)


def _lapse(account, rules, today) -> bool:
    from . import redemption

    left = balance(account)
    if left <= 0 or redemption.reserved(account):
        return False
    if account.expiry_warned_on is None:
        account.expiry_warned_on = today
        account.save()
        _tell(account, _warned_expiry, rules, max(expires_on(account, rules), today + NOTICE), left)
        return True
    if today < max(expires_on(account, rules), account.expiry_warned_on + NOTICE):
        return False
    write(
        account,
        Kind.EXPIRED,
        -left,
        occurred_on=today,
        source_ref=f"{account.pk}:{today.isoformat()}",
    )
    domain_events.publish(
        "crm.points_expired",
        {"account_id": str(account.pk), "customer_id": str(account.customer_id), "points": left},
        producer="crm",
    )
    return True


# Écrire au membre : des faits sur son compte, jamais une offre.


def _tell(account, text, *args) -> None:
    address = customers.email_of(account.customer) if account.customer_id else ""
    if not address:
        return
    house = account.establishment
    language = languages.of(account.customer, house)
    subject, body = text(language, account, *args)
    name = programs.one().name
    mail.message(address, f"{name} : {subject}", f"{body}\n\n{house.name}\n")


def _welcome(language, account, rules):
    say = languages.say
    return (
        say(language, "votre adhésion", "your membership"),
        say(
            language,
            f"Bienvenue. Votre numéro de membre : {account.number}.\n\n"
            f"Le règlement que vous avez accepté :\n\n{programs.terms(rules, language)}",
            f"Welcome. Your member number: {account.number}.\n\n"
            f"The terms you accepted:\n\n{programs.terms(rules, language)}",
        ),
    )


def _promoted(language, account, rules):
    row = programs.level(rules, account.level)
    name = programs.level_name(row, language)
    gives = "".join(f"\n- {line}" for line in programs.benefits(row, language))
    return (
        languages.say(language, f"niveau {name}", f"{name} level"),
        languages.say(
            language, f"Vous passez au niveau {name}.{gives}", f"You have reached {name}.{gives}"
        ),
    )


def _warned_descent(language, account, rules, day):
    row = programs.level(rules, account.level)
    name, when = programs.level_name(row, language), languages.day(day, language)
    nights, points = row["nights"], row["points"]
    needs = [languages.say(language, f"{nights} nuits", f"{nights} nights")] if nights else []
    needs += [languages.say(language, f"{points} points gagnés", f"{points} points earned")] * bool(
        points
    )
    wanted = languages.say(language, " ou ", " or ").join(needs)
    return (
        languages.say(language, "votre niveau", "your level"),
        languages.say(
            language,
            f"Votre niveau {name} se termine le {when}. Pour le garder, il faut {wanted} "
            "sur 12 mois.",
            f"Your {name} level ends on {when}. To keep it, you need {wanted} over 12 months.",
        ),
    )


def _warned_expiry(language, account, rules, day, left):
    when = languages.day(day, language)
    return (
        languages.say(language, "vos points", "your points"),
        languages.say(
            language,
            f"Vos {left} points expirent le {when}, faute de mouvement depuis "
            f"{rules.expiry_months} mois. Un nouveau gain ou une utilisation les garde.",
            f"Your {left} points expire on {when}, after {rules.expiry_months} months without "
            "activity. Earning or using points will keep them.",
        ),
    )


def _announce(program, today) -> int:
    rows = LoyaltyAccount.objects.exclude(status=Status.CLOSED).filter(
        told_notice__lt=program.notice
    )
    batch = rows.filter(pk__in=list(rows.order_by("pk").values_list("pk", flat=True)[:BATCH]))
    return _each(batch, _announced, program, today)


def _announced(account, program, today) -> bool:
    account.told_notice = program.notice
    account.save(update_fields=["told_notice", "updated_at"])
    rules = programs.last()
    if program.ends_on and program.ends_on >= today:
        _tell(account, _ending, program.ends_on)
    elif rules.reduced and rules.valid_from >= today:
        _tell(account, _new_rules, rules)
    return True


def _ending(language, account, day):
    when = languages.day(day, language)
    return (
        languages.say(language, "fin du programme", "end of the programme"),
        languages.say(
            language,
            f"Le programme s'arrête le {when}. Vos achats ne donneront plus de points après "
            "cette date.",
            f"The programme ends on {when}. Purchases will no longer earn points after that date.",
        ),
    )


def _new_rules(language, account, rules):
    when, text = languages.day(rules.valid_from, language), programs.terms(rules, language)
    return (
        languages.say(language, "le règlement change", "new terms"),
        languages.say(
            language,
            f"Le règlement change le {when}. Le nouveau texte :\n\n{text}",
            f"The terms change on {when}. The new text:\n\n{text}",
        ),
    )


# Chercher et montrer.


def search(text=""):
    """Comptes ouverts et clos ; un compte réuni à un autre ne se montre pas."""
    rows = LoyaltyAccount.objects.filter(merged_into=None).select_related("customer")
    text = text.strip()
    if text:
        known = customers.search(text, include_archived=True)
        rows = rows.filter(
            Q(number=text.replace(" ", "")) | Q(customer__in=known.order_by().values("pk"))
        )
    return rows.order_by("-joined_on", "number")


def colleagues():
    return (
        Membership.objects.filter(status=Membership.Status.ACTIVE)
        .select_related("user")
        .order_by("user__last_name", "user__first_name")
    )


def card(row, rules) -> dict:
    return {
        "id": row.pk,
        "number": row.number,
        "customer_id": row.customer_id,
        "customer": row.customer.display_name if row.customer_id else "",
        "status": row.status,
        "level": programs.level_name(programs.level(rules, row.level)),
        "balance": balance(row),
        "joined_on": row.joined_on,
    }


def detail(row, today, user_id) -> dict:
    from . import redemption

    rules = programs.in_force(today) or programs.last()
    rank = programs.rank(rules, row.level)
    nights, points = progress(row, today) if row.customer_id else (0, 0)
    following = rules.levels[rank + 1] if rank + 1 < len(rules.levels) else None
    known, warned, staff = card(row, rules), row.descent_warned_on, row.staff
    held = redemption.reserved(row)
    lives = row.status != Status.CLOSED and known["balance"] > 0
    return {
        **known,
        "reserved": held,
        "version": row.version,
        "establishment": row.establishment,
        "method": row.method,
        "terms": row.terms,
        "level_since": row.level_since,
        "benefits": programs.benefits(rules.levels[rank]),
        "nights_year": nights,
        "points_year": points,
        "next": following and {**following, "name": programs.level_name(following)},
        "ends_on": max(row.review_on, warned + NOTICE) if warned and row.review_on else None,
        "expires_on": expires_on(row, rules) if lives else None,
        "mine": own(row, user_id),
        "staff_id": row.staff_id,
        "staff": f"{staff.first_name} {staff.last_name}".strip() if staff else "",
        "waiting": row.adjustments.filter(status=Adjustment.WAITING).first(),
        "steps": [
            {
                "level": programs.level_name(programs.level(rules, step.level)),
                "since": step.since,
                "reason": step.reason,
            }
            for step in row.steps.order_by("-since", "-created_at")
        ],
    }


def summary(customer, establishment_id) -> dict | None:
    """À l'accueil : le niveau, et rien de plus (11.3)."""
    today = tastes.today(establishment_id)
    account, rules = of(customer), programs.running(today)
    if account is None or rules is None or account.status != Status.ACTIVE:
        return None
    return {
        "id": account.pk,
        "number": account.number,
        "level": programs.level_name(programs.level(rules, account.level)),
    }


def fields(customer, establishment_id, language) -> dict:
    """Champs « niveau » et « solde » d'un message ; vides pour qui n'est pas membre."""
    today = tastes.today(establishment_id)
    account, rules = of(customer), programs.running(today)
    if account is None or rules is None or account.status != Status.ACTIVE:
        return {"niveau": "", "solde": ""}
    return {
        "niveau": programs.level_name(programs.level(rules, account.level), language),
        "solde": str(balance(account)),
    }


def sample(language) -> dict:
    rules = programs.last()
    name = programs.level_name(rules.levels[0], language) if rules else "…"
    return {"niveau": name, "solde": "480"}


# Fusion et anonymisation, dans la transaction du Socle.


def merged(keep, drop) -> None:
    """Un seul compte reste : mouvements réunis, niveau le plus haut gardé (15.1)."""
    old, kept = of(drop), of(keep)
    # Un compte clos suit la fiche, pour le fichier remis au client.
    closed = LoyaltyAccount.objects.filter(customer=drop, status=Status.CLOSED)
    closed.update(customer=keep)
    if old is None:
        return
    if kept is None:
        old.customer = keep
        old.save(update_fields=["customer", "updated_at"])
        return
    kept, old = locked(kept.pk), locked(old.pk)
    waiting = old.adjustments.filter(status=Adjustment.WAITING)
    if waiting.exists():
        approvals.cancel(APPROVAL, waiting.get().pk)
        waiting.update(status=Adjustment.DROPPED)
    kept.joined_on = min(kept.joined_on, old.joined_on)
    kept.active_on = max(kept.active_on, old.active_on)
    kept.staff_id = kept.staff_id or old.staff_id
    if Status.SUSPENDED in (kept.status, old.status):
        kept.status = Status.SUSPENDED
    kept.version += 1
    kept.save()
    old.customer, old.merged_into = keep, kept
    old.status, old.closed_at = Status.CLOSED, timezone.now()
    old.save()
    # Toujours un seul pas entre un compte absorbé et celui qui reste.
    LoyaltyAccount.objects.filter(merged_into=old).update(merged_into=kept)
    rules = programs.in_force(timezone.localdate()) or programs.last()
    if programs.rank(rules, old.level) > programs.rank(rules, kept.level):
        kept.level, kept.level_since, kept.review_on = old.level, old.level_since, old.review_on
        kept.descent_warned_on = old.descent_warned_on
        kept.save()
        LoyaltyStep.objects.create(
            account=kept, level=old.level, since=timezone.localdate(), reason=Reason.MERGE
        )


def anonymised(customer) -> None:
    """Le compte se clôt et ne désigne plus personne ; les mouvements restent pour les chiffres."""
    from . import redemption

    rows = LoyaltyAccount.objects.filter(customer=customer)
    for row in rows.exclude(status=Status.CLOSED).select_for_update():
        redemption.drop_all(row)
        _close(row)
        row.save()
    LoyaltyMovement.objects.filter(account__in=rows).exclude(reason="").update(reason="")
    LoyaltyAdjustment.objects.filter(account__in=rows).exclude(reason="").update(reason="")
    rows.update(customer=None, staff=None)
