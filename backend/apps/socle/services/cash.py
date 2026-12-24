"""Caisses et sessions de caisse, communes au PMS et au POS (spécifications du Socle, 7 ; L6).

Une session va de l'ouverture avec un fonds à la validation par un responsable. Les espèces
ne bougent que par des mouvements ajoutés, jamais corrigés : un écart reste visible
(RG-CAI-05). L'attendu se calcule par devise (section 7.3).
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, User
from apps.core.services import audit, events, parameters

from ..models import CashCount, CashMovement, CashRegister, CashSession, Payment
from . import money, published

Status = CashSession.Status
Move = CashMovement.Kind
# Mouvements saisis à la main ; les autres viennent des encaissements et remboursements.
MANUAL = (Move.DEPOSIT, Move.WITHDRAWAL, Move.EXPENSE)
OUTGOING = (Move.WITHDRAWAL, Move.EXPENSE)
# Coupures proposées au comptage ; une autre devise se compte en un seul montant.
FACES = {
    "USD": ["100", "50", "20", "10", "5", "2", "1"],
    "CDF": ["20000", "10000", "5000", "1000", "500", "200", "100", "50"],
    "EUR": ["500", "200", "100", "50", "20", "10", "5", "2", "1"],
}


# Contrôles des modules avant la clôture d'une session, et copies qu'ils gardent à sa validation.
# Chacun reçoit la session verrouillée ; un contrôle lève `Refused` pour l'empêcher.
CLOSING_CHECKS: list = []
VALIDATION_HANDLERS: list = []


# Caisses.


def _currencies(establishment, currency, currencies) -> list[str]:
    codes = [money.currency(c).code for c in dict.fromkeys([currency, *(currencies or [])])]
    accepted = establishment.accepted_currencies or [establishment.main_currency]
    refused = [c for c in codes if c not in accepted]
    if refused:
        raise Refused(
            f"L'établissement n'accepte pas : {', '.join(refused)}.", code="DEVISE_NON_ACCEPTEE"
        )
    return codes


def add_register(*, establishment_id, code, name, currency, currencies=None) -> CashRegister:
    establishment = Establishment.objects.get(pk=establishment_id)
    codes = _currencies(establishment, currency, currencies)
    with transaction.atomic():
        try:
            with transaction.atomic():
                register = CashRegister.objects.create(
                    establishment=establishment,
                    code=code.strip().upper(),
                    name=name.strip(),
                    currency=codes[0],
                    currencies=codes,
                )
        except IntegrityError:
            raise Refused(f"Le code {code} existe déjà.", code="CODE_EXISTANT") from None
        audit.record(
            "cash_register.create", register, after={"code": register.code, "currencies": codes}
        )
    return register


def update_register(register_id, *, name=None, currencies=None, active=None) -> CashRegister:
    with transaction.atomic():
        register = CashRegister.objects.select_for_update().get(pk=register_id)
        before = {
            "name": register.name,
            "currencies": register.currencies,
            "active": register.active,
        }
        if name is not None:
            register.name = name.strip()
        if currencies is not None:
            register.currencies = _currencies(register.establishment, register.currency, currencies)
        if active is not None:
            if not active and register.sessions.filter(status__in=[Status.OPEN, Status.CLOSING]):
                raise Refused("Fermez d'abord la session en cours.", code="CAISSE_OUVERTE")
            register.active = active
        register.save()
        audit.record(
            "cash_register.edit",
            register,
            before=before,
            after={
                "name": register.name,
                "currencies": register.currencies,
                "active": register.active,
            },
        )
    return register


# Sessions.


def current(establishment_id, user_id) -> CashSession | None:
    """Session ouverte du caissier dans l'établissement (service session_ouverte, 11.2)."""
    if not user_id:
        return None
    return (
        CashSession.objects.filter(
            establishment_id=establishment_id, opened_by_id=user_id, status=Status.OPEN
        )
        .select_related("register")
        .first()
    )


def open_sessions(establishment_id):
    """Sessions ouvertes ou en clôture : la clôture de journée du PMS attend (RG-CAI-07)."""
    return CashSession.objects.filter(
        establishment_id=establishment_id, status__in=[Status.OPEN, Status.CLOSING]
    )


def _amounts(values, currencies) -> dict[str, Decimal]:
    result = {}
    for code, value in (values or {}).items():
        code = code.upper()
        if code not in currencies:
            raise Refused(f"La caisse n'accepte pas la devise {code}.", code="DEVISE_NON_ACCEPTEE")
        value = Decimal(value)
        if value < 0:
            raise Refused("Un montant de caisse n'est jamais négatif.", code="MONTANT_INVALIDE")
        result[code] = money.quantize(value, code)
    return result


def open(register_id, *, user_id, floats=None, from_previous=False) -> CashSession:  # noqa: A001
    """Ouverture avec un fonds par devise ; la passation reprend le comptage précédent (7.4)."""
    with transaction.atomic():
        register = CashRegister.objects.select_for_update().get(pk=register_id)
        if not register.active:
            raise Refused("Cette caisse est désactivée.", code="CAISSE_INACTIVE")
        busy = register.sessions.filter(status__in=[Status.OPEN, Status.CLOSING]).first()
        if busy:
            cashier = User.objects.filter(pk=busy.opened_by_id).first()
            name = f"{cashier.first_name} {cashier.last_name}".strip() if cashier else "?"
            raise Refused(f"Cette caisse est déjà ouverte par {name}.", code="CAISSE_DEJA_OUVERTE")
        if current(register.establishment_id, user_id):
            raise Refused(
                "Vous avez déjà une session ouverte dans cet établissement.",
                code="SESSION_DEJA_OUVERTE",
            )
        previous = None
        if from_previous:
            previous = (
                register.sessions.filter(status__in=[Status.CLOSED, Status.VALIDATED])
                .order_by("-closed_at")
                .first()
            )
            if previous is None:
                raise Refused(
                    "Aucune session précédente sur cette caisse.", code="PASSATION_IMPOSSIBLE"
                )
            floats = {c.currency: c.counted for c in previous.counts.all() if c.counted is not None}
        amounts = _amounts(floats, register.currencies)
        session = CashSession.objects.create(
            establishment_id=register.establishment_id,
            register=register,
            opened_by_id=user_id,
            opened_at=timezone.now(),
            previous=previous,
        )
        for code in register.currencies:
            CashCount.objects.create(
                session=session, currency=code, opening_float=amounts.get(code, Decimal(0))
            )
        audit.record(
            "cash_session.open",
            session,
            after={"register": register.code, "floats": {k: str(v) for k, v in amounts.items()}},
        )
    return session


def _own_open(session_id, user_id) -> CashSession:
    session = CashSession.objects.select_for_update().get(pk=session_id)
    if str(session.opened_by_id) != str(user_id):
        raise Refused("Seul le caissier de la session peut y agir.", code="SESSION_D_UN_AUTRE")
    if session.status != Status.OPEN:
        raise Refused(
            "La session n'est plus ouverte : aucun mouvement possible.", code="CAISSE_FERMEE"
        )
    return session


def move(session, kind, amount, currency, *, reason="", reference="", payment=None, key=""):
    """Mouvement signé : positif entre dans le tiroir, négatif en sort."""
    currency = currency.upper()
    if currency not in session.register.currencies:
        raise Refused(f"La caisse n'accepte pas la devise {currency}.", code="DEVISE_NON_ACCEPTEE")
    return CashMovement.objects.create(
        session=session,
        kind=kind,
        amount=amount,
        currency=currency,
        reason=reason,
        reference=reference,
        payment=payment,
        idempotency_key=key,
    )


def add_movement(
    session_id, *, user_id, kind, amount, currency, reason="", reference="", key="", origin=None
):
    """Dépôt, retrait ou dépense de petite caisse, avec motif (RG-CAI-08). `origin` : la pièce d'un
    autre module que cette dépense règle, transmise telle quelle à la comptabilité."""
    key = (key or "").strip()
    if not key:
        raise Refused("Clé d'idempotence obligatoire.", code="CLE_IDEMPOTENCE_OBLIGATOIRE")
    existing = CashMovement.objects.filter(idempotency_key=key).first()
    if existing:
        return existing
    if kind not in MANUAL:
        raise Refused("Mouvement non autorisé à la main.", code="MOUVEMENT_INVALIDE")
    reason = (reason or "").strip()
    amount = Decimal(amount)
    if amount <= 0 or money.quantize(amount, currency) != amount:
        raise Refused("Montant invalide.", code="MONTANT_INVALIDE")
    if kind in OUTGOING:
        if not reason:
            raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
        session = CashSession.objects.get(pk=session_id)
        threshold = Decimal(
            parameters.get(
                "socle.cash_receipt_threshold", establishment_id=session.establishment_id
            )
        )
        if amount > threshold and not (reference or "").strip():
            raise Refused(
                f"Au-delà de {threshold}, un justificatif est obligatoire.",
                code="JUSTIFICATIF_OBLIGATOIRE",
            )
    with transaction.atomic():
        session = _own_open(session_id, user_id)
        signed = -amount if kind in OUTGOING else amount
        movement = move(
            session,
            kind,
            signed,
            currency,
            reason=reason,
            reference=(reference or "").strip(),
            key=key,
        )
        audit.record(
            "cash_session.movement",
            session,
            after={"kind": kind, "amount": str(signed), "currency": currency, "reason": reason},
        )
        published.cash_moved(movement, origin)
    return movement


def give_back(key, *, reason, origin=None) -> CashMovement | None:
    """Annule une dépense dans sa session. Rien si elle n'existe pas, ou si la caisse est fermée :
    son comptage ne change plus."""
    with transaction.atomic():
        spent = CashMovement.objects.filter(idempotency_key=key, kind=Move.EXPENSE).first()
        if spent is None:
            return None
        session = CashSession.objects.select_for_update().get(pk=spent.session_id)
        if session.status != Status.OPEN:
            return None
        back = CashMovement.objects.filter(idempotency_key=f"{key}:retour").first()
        if back:
            return back
        back = move(
            session,
            Move.REVERSAL,
            -spent.amount,
            spent.currency,
            reason=reason,
            reference=spent.reference,
            key=f"{key}:retour",
        )
        published.cash_moved(back, origin)
        return back


def unvalidated(establishment_ids) -> list[CashSession]:
    """Sessions sans l'accord d'un responsable (interface de la Comptabilité)."""
    return list(
        CashSession.objects.select_related("establishment", "register")
        .filter(establishment_id__in=establishment_ids)
        .exclude(status=Status.VALIDATED)
    )


def tills(establishment_ids) -> list[dict]:
    """Ce que chaque caisse contient depuis sa dernière session, par devise (interface de la
    Comptabilité, RG-TRE-05). `settled` : cette session est validée."""
    sessions = (
        CashSession.objects.filter(establishment_id__in=establishment_ids, register__active=True)
        .select_related("establishment", "register")
        .prefetch_related("counts")
        .order_by("register_id", "-opened_at")
        .distinct("register_id")
    )
    return [
        {
            "establishment_id": session.establishment_id,
            "register": session.register.name,
            "currency": count.currency,
            "amount": count.counted,
            "settled": session.status == Status.VALIDATED,
            "accounting_account": published.cash_account(session.establishment_id, count.currency),
        }
        for session in sessions
        for count in session.counts.all()
    ]


def expected(session) -> dict[str, Decimal]:
    """Fonds + espèces reçues − monnaie rendue − remboursements − retraits + dépôts (7.3)."""
    totals = {c.currency: c.opening_float for c in session.counts.all()}
    rows = session.movements.values("currency").annotate(total=Sum("amount"))
    for row in rows:
        totals[row["currency"]] = totals.get(row["currency"], Decimal(0)) + row["total"]
    return totals


def other_methods(session) -> list[dict]:
    """Cartes, virements, mobile money… : un résumé à part, ils n'entrent pas dans le tiroir."""
    rows = (
        Payment.objects.filter(cash_session=session)
        .exclude(method__kind="especes")
        .exclude(status__in=[Payment.Status.RECORDED, Payment.Status.REVERSED])
        .values("method__name", "currency")
        .annotate(total=Sum(F("amount") + F("tip")))
        .order_by("method__name")
    )
    return [
        {"method": r["method__name"], "currency": r["currency"], "total": r["total"]} for r in rows
    ]


def start_closing(session_id, *, user_id, forced=False) -> CashSession:
    """En clôture : plus aucun mouvement, place au comptage (workflow 9.5)."""
    with transaction.atomic():
        session = CashSession.objects.select_for_update().get(pk=session_id)
        if session.status != Status.OPEN:
            raise Refused("Cette session n'est pas ouverte.", code="CAISSE_FERMEE")
        if forced:
            if not is_forgotten(session):
                raise Refused(
                    "Seule une session oubliée se met en clôture d'office.",
                    code="SESSION_NON_OUBLIEE",
                )
            session.forced_by_id = user_id
        elif str(session.opened_by_id) != str(user_id):
            raise Refused(
                "Seul le caissier de la session peut la clôturer.", code="SESSION_D_UN_AUTRE"
            )
        for check in CLOSING_CHECKS:
            check(session)
        session.status = Status.CLOSING
        session.closing_at = timezone.now()
        session.save()
        audit.record(
            "cash_session.closing",
            session,
            before={"status": Status.OPEN},
            after={"status": Status.CLOSING, "forced": forced},
        )
    return session


def _threshold(session) -> Decimal:
    return Decimal(
        parameters.get(
            "socle.cash_discrepancy_threshold", establishment_id=session.establishment_id
        )
    )


def _faces(quantities, counted, currency) -> list[dict]:
    """Coupures comptées ; ce qu'elles n'expliquent pas du compté reste « pièces et autres »."""
    rows = {}
    for face, quantity in (quantities or {}).items():
        try:
            face = Decimal(face)
            wrong = quantity < 0 or face <= 0 or money.quantize(face, currency) != face
        except ArithmeticError:
            wrong = True
        if wrong:
            raise Refused(f"Coupure invalide en {currency}.", code="MONTANT_INVALIDE")
        if quantity:
            rows[face] = rows.get(face, 0) + quantity
    if sum((face * quantity for face, quantity in rows.items()), Decimal(0)) > counted:
        raise Refused(
            f"Les coupures dépassent le montant compté en {currency}.", code="COMPTAGE_INCOHERENT"
        )
    return [
        {"face": f"{face.normalize():f}", "quantity": rows[face]}
        for face in sorted(rows, reverse=True)
    ]


def close(session_id, *, user_id, counted, denominations=None, reason="") -> CashSession:
    """Comptage par devise, attendu, écart ; motif obligatoire au-delà du seuil (RG-CAI-06).

    `denominations` détaille le compté : {"USD": {"50": 3}}, facultatif (décision 0039).
    """
    with transaction.atomic():
        session = (
            CashSession.objects.select_for_update().select_related("register").get(pk=session_id)
        )
        if session.status == Status.OPEN and str(session.opened_by_id) == str(user_id):
            start_closing(session.pk, user_id=user_id)
            session.refresh_from_db()
        if session.status != Status.CLOSING:
            raise Refused("Cette session n'est pas en clôture.", code="CAISSE_FERMEE")
        if str(session.opened_by_id) != str(user_id) and not session.forced_by_id:
            raise Refused(
                "Seul le caissier de la session peut la compter.", code="SESSION_D_UN_AUTRE"
            )
        amounts = _amounts(counted, session.register.currencies)
        missing = [c for c in session.register.currencies if c not in amounts]
        if missing:
            raise Refused(
                f"Saisissez le comptage pour : {', '.join(missing)}.", code="COMPTAGE_INCOMPLET"
            )
        details = {code.upper(): faces for code, faces in (denominations or {}).items()}
        unknown = [code for code in details if code not in amounts]
        if unknown:
            raise Refused(
                f"La caisse n'accepte pas la devise {unknown[0]}.", code="DEVISE_NON_ACCEPTEE"
            )
        attendu = expected(session)
        main = session.establishment.main_currency or session.register.currency
        gap = Decimal(0)
        for count in session.counts.all():
            count.expected = attendu.get(count.currency, Decimal(0))
            count.counted = amounts[count.currency]
            count.difference = count.counted - count.expected
            count.denominations = _faces(details.get(count.currency), count.counted, count.currency)
            count.save()
            if count.difference:
                gap += abs(count.difference) * money.rate(count.currency, main)
        reason = (reason or "").strip()
        if gap > _threshold(session) and not reason:
            raise Refused(
                "Écart au-delà du seuil : le motif est obligatoire.",
                code="ECART_MOTIF_OBLIGATOIRE",
            )
        session.status = Status.CLOSED
        session.closed_at = timezone.now()
        session.discrepancy_reason = reason[:300]
        session.save()
        audit.record(
            "cash_session.close",
            session,
            before={"status": Status.CLOSING},
            after={
                "status": Status.CLOSED,
                "differences": {
                    c.currency: str(c.difference) for c in session.counts.all() if c.difference
                },
                "reason": session.discrepancy_reason,
            },
        )
    return session


def validate(session_id, *, user_id, note="") -> CashSession:
    """Un responsable valide ; le caissier ne valide jamais sa propre session (RG-CAI-09)."""
    with transaction.atomic():
        session = CashSession.objects.select_for_update().get(pk=session_id)
        if session.status != Status.CLOSED:
            raise Refused("Seule une session fermée se valide.", code="SESSION_NON_FERMEE")
        if str(session.opened_by_id) == str(user_id):
            raise Refused(
                "Vous ne pouvez pas valider votre propre session.", code="SEPARATION_DES_TACHES"
            )
        session.status = Status.VALIDATED
        session.validated_by_id = user_id
        session.validated_at = timezone.now()
        session.validation_note = (note or "").strip()[:300]
        session.save()
        audit.record(
            "cash_session.validate",
            session,
            before={"status": Status.CLOSED},
            after={"status": Status.VALIDATED, "note": session.validation_note},
        )
        for handler in VALIDATION_HANDLERS:
            handler(session)
        events.emit("cash_session.validated", payload={"session_id": str(session.pk)})
        published.cash_session_validated(session)
    return session


def is_forgotten(session) -> bool:
    """Ouverte plus longtemps que la durée paramétrée : signalée au responsable (7.4)."""
    if session.status != Status.OPEN:
        return False
    hours = parameters.get("socle.max_session_hours", establishment_id=session.establishment_id)
    return timezone.now() - session.opened_at > datetime.timedelta(hours=hours)


def blind(session) -> bool:
    """Comptage à l'aveugle : l'attendu ne s'affiche qu'après la saisie du compté."""
    return session.status in (Status.OPEN, Status.CLOSING) and bool(
        parameters.get("socle.blind_count", establishment_id=session.establishment_id)
    )
