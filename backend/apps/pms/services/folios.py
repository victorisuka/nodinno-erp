"""Folios et charges d'un séjour, facturés par le Socle (spécifications du PMS, section 8).

Le folio rassemble des lignes déjà calculées ; il ne calcule pas de facture. Une charge
postée est immuable (la base le garantit) : on la corrige par une charge inverse avec motif.
Les nuitées se postent une seule fois par nuit : à la demande, au départ, puis chaque nuit
par la clôture de journée (lot P-L8).
"""

import datetime
import re
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, Max, Q, Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, events, parameters
from apps.socle.models import Tax
from apps.socle.services import customers, invoices, languages, money, payments, taxes

from ..models import Charge, Folio, Reservation, ReservationGroup, Stay
from . import credit as accounts
from . import pricing, rooms

Kind = Charge.Kind
Origin = Charge.Origin
FOLIO_ORIGIN = "folio"
DEPOSIT_ORIGIN = "reservation"
NIGHT_LABEL = re.compile(r"Nuitée du (\d{2})/(\d{2})/(\d{4}) — chambre ?(.*)")
LOYALTY_LABEL = "Remise de fidélité ({} points)"
LOYALTY_POINTS = re.compile(r"Remise de fidélité \((\d+) points\)")
ENGLISH_LABELS = {"Arrivée anticipée": "Early check-in", "Départ tardif": "Late check-out"}
TIME_SUPPLEMENTS = {
    "early_check_in": ("pms.early_check_in_percent", "Arrivée anticipée"),
    "late_check_out": ("pms.late_check_out_percent", "Départ tardif"),
}


def _taxes(rows) -> list[dict]:
    """Taxes figées sur la ligne. Une nuit réservée avant la décision 0040 n'a ni type ni mode :
    ils viennent de la taxe, où ils ne changent jamais."""
    missing = [t["code"] for t in rows if not t.get("kind") or not t.get("mode")]
    known = {t.code: t for t in Tax.objects.filter(code__in=missing)} if missing else {}
    return [
        {
            "code": t["code"],
            "name": t["name"],
            "kind": t.get("kind") or getattr(known.get(t["code"]), "kind", ""),
            "mode": t.get("mode") or getattr(known.get(t["code"]), "mode", ""),
            "rate": str(t["rate"]),
            "amount": str(t["amount"]),
        }
        for t in rows
    ]


def _negated(rows) -> list[dict]:
    return [{**t, "amount": str(-Decimal(t["amount"]))} for t in rows]


# Folios.


def main_folio(stay) -> Folio:
    """Folio principal ouvert du séjour ; recréé au nom du client si tous sont facturés."""
    folio = stay.folios.filter(status=Folio.Status.OPEN).order_by("sequence").first()
    if folio is not None:
        return folio
    return open_folio(stay, payer_id=_default_payer(stay.reservation))


def _default_payer(reservation):
    group = reservation.group
    if group is not None and group.billing == ReservationGroup.Billing.LEADER:
        return group.leader_id
    return reservation.customer_id


def open_for_stay(stay) -> None:
    """Folios à l'arrivée : un seul, ou deux quand un groupe se facture en mixte (6.8)."""
    reservation = stay.reservation
    group = reservation.group
    mixed = group is not None and group.billing == ReservationGroup.Billing.MIXED
    if mixed and group.leader_id != reservation.customer_id:
        open_folio(stay, payer_id=group.leader_id, routes=[Kind.NIGHT])
        open_folio(
            stay,
            payer_id=reservation.customer_id,
            routes=[Kind.SUPPLEMENT, Kind.SERVICE, Kind.ADJUSTMENT],
        )
    else:
        open_folio(stay, payer_id=_default_payer(reservation))


def open_folio(stay, *, payer_id, routes=()) -> Folio:
    payer = customers.resolve(payer_id)
    unknown = set(routes) - set(Kind.values)
    if unknown:
        raise Refused(f"Sortes de charges inconnues : {', '.join(sorted(unknown))}.")
    sequence = (stay.folios.aggregate(top=Max("sequence"))["top"] or 0) + 1
    folio = Folio.objects.create(stay=stay, sequence=sequence, payer=payer, routes=list(routes))
    audit.record("folio.open", folio, after={"payer": payer.number, "routes": list(routes)})
    return folio


def set_routes(folio_id, routes) -> Folio:
    with transaction.atomic():
        folio = _open_folio(folio_id)
        unknown = set(routes) - set(Kind.values)
        if unknown:
            raise Refused(f"Sortes de charges inconnues : {', '.join(sorted(unknown))}.")
        before = folio.routes
        folio.routes = list(routes)
        folio.save()
        audit.record(
            "folio.routes", folio, before={"routes": before}, after={"routes": folio.routes}
        )
    return folio


def _open_folio(folio_id) -> Folio:
    folio = Folio.objects.select_for_update().get(pk=folio_id)
    if folio.status != Folio.Status.OPEN:
        raise Refused(
            "Ce folio est facturé : une nouvelle charge va sur un autre folio.",
            code="FOLIO_FACTURE",
        )
    return folio


def _target(stay, kind, folio_id=None) -> Folio:
    """Folio demandé, sinon celui dont le routage prend cette sorte, sinon le principal."""
    if folio_id:
        folio = _open_folio(folio_id)
        if folio.stay_id != stay.pk:
            raise Refused("Ce folio appartient à un autre séjour.")
        return folio
    routed = [
        f
        for f in stay.folios.filter(status=Folio.Status.OPEN).order_by("sequence")
        if kind in (f.routes or [])
    ]
    return routed[0] if routed else main_folio(stay)


def _stay(reservation_id, *, open_only=True) -> Stay:
    reservation = Reservation.objects.get(pk=reservation_id)
    stay = Stay.objects.filter(reservation=reservation).first()
    if stay is None or (open_only and reservation.status != Reservation.Status.CHECKED_IN):
        raise Refused("Ce client n'est pas installé.", code="SEJOUR_INACTIF")
    return stay


# Charges.


def _payload(charge, folio) -> dict:
    """La charge complète : la Comptabilité en tire le produit et la taxe (décision C7)."""
    stay, payer = charge.stay, folio.payer
    known = taxes.known(tax["code"] for tax in charge.taxes)
    amounts = {tax["code"]: Decimal(tax["amount"]) for tax in charge.taxes}
    return {
        "charge_id": str(charge.pk),
        "folio_id": str(folio.pk),
        "reservation_id": str(stay.reservation_id),
        "reservation_number": stay.reservation.number,
        "establishment_id": str(stay.establishment_id),
        "customer_id": str(payer.pk),
        "customer_number": payer.number,
        "customer_name": payer.display_name,
        "kind": charge.kind,
        "origin": charge.origin,
        "label": charge.label,
        "family": charge.family,
        "currency": stay.reservation.currency,
        "total_ht": str(charge.total_ht),
        "total": str(charge.total),
        "taxes": [
            {
                "code": tax["code"],
                "name": tax["name"],
                "rate": str(tax["rate"]),
                "base": None if base is None else str(base),
                "amount": str(tax["amount"]),
            }
            for tax in charge.taxes
            for base in [taxes.base_of(charge.total_ht, tax["code"], amounts, known)]
        ],
        "operating_date": charge.operating_date.isoformat(),
        # Une charge inverse se convertit au taux de celle qu'elle annule.
        "rate_at": (charge.reverses or charge).created_at.isoformat(),
    }


def _post(stay, folio, **fields) -> Charge:
    try:
        with transaction.atomic():
            charge = Charge.objects.create(
                stay=stay,
                folio=folio,
                operating_date=rooms.today(stay.establishment_id),
                **fields,
            )
    except IntegrityError as error:
        if "charge_night_once" in str(error) or "charge_reference_once" in str(error):
            raise Refused("Cette charge est déjà postée.", code="CHARGE_DEJA_POSTEE") from None
        raise
    domain_events.publish(
        "charge.posted",
        _payload(charge, folio),
        producer="pms",
        version=2,
    )
    events.emit("folio.changed", payload={"folio_id": str(folio.pk)})
    return charge


def post_nights(stay, until) -> list[Charge]:
    """Poste les nuitées échues (nuits avant `until`) au prix copié (RG-CLO-02, RG-TAR-03)."""
    reservation = stay.reservation
    posted = set(stay.charges.filter(origin=Origin.NIGHT).values_list("night_date", flat=True))
    rooms_by_night = {
        night: segment.room.number
        for segment in stay.rooms.select_related("room")
        for night in _days(segment.start, segment.end)
    }
    created = []
    for night in reservation.nights.filter(date__lt=until).order_by("date"):
        if night.date in posted:
            continue
        room = rooms_by_night.get(night.date, "")
        created.append(
            _post(
                stay,
                _target(stay, Kind.NIGHT),
                kind=Kind.NIGHT,
                origin=Origin.NIGHT,
                reference=night.date.isoformat(),
                label=f"Nuitée du {night.date:%d/%m/%Y} — chambre {room}".strip(),
                family=pricing.ROOM_FAMILY,
                quantity=Decimal(1),
                unit_price=night.total_ht,
                total_ht=night.total_ht,
                total=night.total,
                taxes=_taxes(night.taxes),
                night_date=night.date,
            )
        )
    return created


def _days(start, end):
    day = start
    while day < end:
        yield day
        day = day.fromordinal(day.toordinal() + 1)


def post_due_nights(reservation_id) -> list[Charge]:
    """Nuitées des nuits déjà passées (avant la date d'exploitation)."""
    with transaction.atomic():
        stay = _stay(reservation_id)
        return post_nights(stay, rooms.today(stay.establishment_id))


def post_service(
    reservation_id,
    *,
    label,
    quantity,
    unit_price,
    family,
    folio_id=None,
    reason="",
    kind=None,
    accept_over_limit=False,
    may_exceed=False,
) -> Charge:
    """Service ou ajustement saisi (8.1, 8.3) ; un montant négatif exige un motif.

    Les taxes viennent du Socle, pour la famille de vente et la date d'exploitation.
    """
    quantity, unit_price = Decimal(quantity), Decimal(unit_price)
    label, reason = (label or "").strip(), (reason or "").strip()
    if not label:
        raise Refused("Le libellé est obligatoire.")
    if quantity <= 0:
        raise Refused("La quantité est positive.")
    negative = unit_price < 0
    if negative and not reason:
        raise Refused("Un montant négatif exige un motif.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        stay = _stay(reservation_id)
        reservation = stay.reservation
        kind = kind or (Kind.ADJUSTMENT if negative else Kind.SERVICE)
        computed = taxes.calculate(
            [taxes.Line(quantity=quantity, unit_price=abs(unit_price), family=family, label=label)],
            establishment_id=stay.establishment_id,
            currency=reservation.currency,
            on_date=rooms.today(stay.establishment_id),
            customer_id=reservation.customer_id,
        )["lines"][0]
        sign = Decimal(-1) if negative else Decimal(1)
        rows = _taxes(computed["taxes"])
        charge = _post(
            stay,
            _target(stay, kind, folio_id),
            kind=kind,
            origin=Origin.MANUAL,
            label=label,
            family=family,
            quantity=quantity,
            unit_price=unit_price,
            total_ht=sign * computed["total_ht"],
            total=sign * computed["total"],
            taxes=_negated(rows) if negative else rows,
            reason=reason,
        )
        if not negative:
            accounts.check(
                charge.folio.payer,
                target=charge,
                accept=accept_over_limit,
                may_exceed=may_exceed,
                reason=reason,
            )
        audit.record(
            "folio.post",
            charge,
            after={"label": label, "total": str(charge.total), "reason": reason},
        )
    return charge


def post_time_supplement(reservation_id, which, *, folio_id=None) -> Charge:
    """Arrivée anticipée ou départ tardif (7.2) : part de la nuit, avec l'accord du client."""
    setting, label = TIME_SUPPLEMENTS[which]
    with transaction.atomic():
        stay = _stay(reservation_id)
        reservation = stay.reservation
        percent = Decimal(parameters.get(setting, establishment_id=stay.establishment_id) or 0)
        if percent <= 0:
            raise Refused("Aucun supplément n'est paramétré.", code="SUPPLEMENT_NON_PARAMETRE")
        nights = reservation.nights.order_by("date")
        night = nights.first() if which == "early_check_in" else nights.last()
        price = money.quantize(night.total_ht * percent / Decimal(100), reservation.currency)
        if Charge.objects.filter(stay=stay, kind=Kind.SUPPLEMENT, reference=which).exists():
            raise Refused("Ce supplément est déjà posté.", code="CHARGE_DEJA_POSTEE")
        computed = taxes.calculate(
            [taxes.Line(quantity=1, unit_price=price, family=pricing.ROOM_FAMILY, label=label)],
            establishment_id=stay.establishment_id,
            currency=reservation.currency,
            on_date=rooms.today(stay.establishment_id),
            customer_id=reservation.customer_id,
        )["lines"][0]
        charge = _post(
            stay,
            _target(stay, Kind.SUPPLEMENT, folio_id),
            kind=Kind.SUPPLEMENT,
            origin=Origin.MANUAL,
            reference=which,
            label=label,
            family=pricing.ROOM_FAMILY,
            quantity=Decimal(1),
            unit_price=price,
            total_ht=computed["total_ht"],
            total=computed["total"],
            taxes=_taxes(computed["taxes"]),
        )
        audit.record("folio.post", charge, after={"label": label, "total": str(charge.total)})
    return charge


def _reverse(charge, folio, *, origin, reason) -> Charge:
    return _post(
        charge.stay,
        folio,
        kind=charge.kind,
        origin=origin,
        reference=str(charge.pk),
        label=f"Annulation : {charge.label}",
        family=charge.family,
        quantity=charge.quantity,
        unit_price=-charge.unit_price,
        total_ht=-charge.total_ht,
        total=-charge.total,
        taxes=_negated(charge.taxes),
        reverses=charge,
        reason=reason,
    )


def _live(charge_id) -> Charge:
    charge = Charge.objects.select_related("folio", "stay").get(pk=charge_id)
    _open_folio(charge.folio_id)
    if charge.reverses_id or Charge.objects.filter(reverses=charge, folio=charge.folio).exists():
        raise Refused("Cette charge est déjà annulée ou transférée.", code="CHARGE_ANNULEE")
    return charge


# Une charge venue d'un autre module se corrige là où elle est née : sinon l'addition ou le
# ticket resterait réglé sans l'être nulle part.
ELSEWHERE = {
    Origin.POS: (
        "Cette charge vient du point de vente : annulez l'imputation sur l'addition.",
        "CHARGE_DU_POINT_DE_VENTE",
    ),
    Origin.LAUNDRY: (
        "Cette charge vient de la blanchisserie : corrigez le ticket de linge.",
        "CHARGE_DE_LA_BLANCHISSERIE",
    ),
    Origin.LOYALTY: (
        "C'est une remise de fidélité : retirez-la depuis « Points de fidélité ».",
        "REMISE_FIDELITE_PRESENTE",
    ),
}


def _source(charge) -> str:
    """Origine de la charge, même après un transfert entre folios."""
    while charge.origin == Origin.TRANSFER:
        charge = Charge.objects.get(pk=charge.reference)
    return charge.origin


def correct(charge_id, *, reason) -> Charge:
    """Correction (RG-FOL-02) : une charge inverse, sur le même folio, avec motif."""
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        charge = _live(charge_id)
        if found := ELSEWHERE.get(_source(charge)):
            message, code = found
            raise Refused(message, code=code)
        reversal = _reverse(charge, charge.folio, origin=Origin.CORRECTION, reason=reason)
        audit.record(
            "folio.correct",
            charge,
            before={"total": str(charge.total)},
            after={"reversal": str(reversal.pk), "reason": reason},
        )
    return reversal


def transfer(charge_id, *, folio_id, reason, accept_over_limit=False, may_exceed=False) -> Charge:
    """Transfert (8.2, RG-FOL-03) : deux charges opposées ; le total du séjour ne bouge pas."""
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        charge = _live(charge_id)
        target = _open_folio(folio_id)
        if target.stay_id != charge.stay_id or target.pk == charge.folio_id:
            raise Refused("Choisissez un autre folio du même séjour.")
        if charge.origin == Origin.LOYALTY:  # Les points servent sur la note du membre.
            message, code = ELSEWHERE[Origin.LOYALTY]
            raise Refused(message, code=code)
        _reverse(charge, charge.folio, origin=Origin.TRANSFER, reason=reason)
        copy = _post(
            charge.stay,
            target,
            kind=charge.kind,
            origin=Origin.TRANSFER,
            reference=str(charge.pk),
            label=charge.label,
            family=charge.family,
            quantity=charge.quantity,
            unit_price=charge.unit_price,
            total_ht=charge.total_ht,
            total=charge.total,
            taxes=charge.taxes,
            night_date=None,
            reason=reason,
        )
        accounts.check(
            target.payer,
            target=copy,
            accept=accept_over_limit,
            may_exceed=may_exceed,
            reason=reason,
        )
        audit.record(
            "folio.transfer",
            charge,
            before={"folio": charge.folio.sequence},
            after={"folio": target.sequence, "reason": reason},
        )
    return copy


# Soldes.


def _payments(folio) -> list:
    """Encaissements qui peuvent régler ce folio.

    Un acompte de la réservation va au premier folio ouvert dont le payeur est celui qui l'a
    versé (ou une personne de sa société) : le Socle refuse de régler la facture d'un tiers.
    """
    found = [
        p
        for p in payments.by_origin(FOLIO_ORIGIN, folio.pk)
        if payments.can_settle(p, folio.payer_id)
    ]
    opened = list(folio.stay.folios.filter(status=Folio.Status.OPEN).order_by("sequence"))
    for payment in payments.by_origin(DEPOSIT_ORIGIN, folio.stay.reservation_id):
        target = next((f for f in opened if payments.can_settle(payment, f.payer_id)), None)
        if target is not None and target.pk == folio.pk:
            found.append(payment)
    return found


def charged(folio) -> Decimal:
    return folio.charges.aggregate(total=Sum("total"))["total"] or Decimal(0)


def credit(folio) -> Decimal:
    """Encaissements encore libres, convertis dans la devise du séjour."""
    code = folio.stay.reservation.currency
    total = Decimal(0)
    for payment in _payments(folio):
        free = payments.available(payment)
        if free > 0:
            total += (
                free
                if payment.currency == code
                else money.convert(free, payment.currency, code)["amount"]
            )
    return money.quantize(total, code)


def balance(folio) -> Decimal:
    """Solde : charges moins encaissements libres ; facturé, le dû de la facture."""
    if folio.invoice_id:
        return payments.balance_due(folio.invoice)
    return charged(folio) - credit(folio)


def stay_balance(stay) -> Decimal:
    return sum((balance(f) for f in stay.folios.all()), Decimal(0))


# Facture.


def _english(label) -> str:
    """Traduction des libellés écrits par le logiciel ; vide pour un libellé saisi."""
    if label.startswith("Annulation : "):
        inner = _english(label.removeprefix("Annulation : "))
        return f"Cancellation: {inner}" if inner else ""
    night = NIGHT_LABEL.fullmatch(label)
    if night:
        day, month, year, room = night.groups()
        date = datetime.date(int(year), int(month), int(day))
        return f"Night of {languages.day(date, 'en')}" + (f", room {room}" if room else "")
    loyal = LOYALTY_POINTS.fullmatch(label)
    if loyal:
        return f"Loyalty discount ({loyal.group(1)} points)"
    return ENGLISH_LABELS.get(label, "")


def _label(label, language) -> str:
    """Une facture en anglais garde le libellé français du folio (décision 0036)."""
    english = _english(label) if language == languages.ENGLISH else ""
    return f"{label} / {english}" if english else label


def _lines(folio, language=languages.FRENCH) -> list[dict]:
    """Lignes facturables : une charge annulée et son inverse sur le même folio s'effacent."""
    rows = list(folio.charges.order_by("operating_date", "created_at"))
    cancelled = {c.reverses_id for c in rows if c.reverses_id} | {
        c.pk for c in rows if c.reverses_id
    }
    return [
        {
            "label": _label(c.label, language),
            "quantity": c.quantity,
            "unit_price": c.unit_price,
            "family": c.family,
            "total_ht": c.total_ht,
            "total": c.total,
            "taxes": c.taxes,
            "loyalty_amount": -c.total if c.origin == Origin.LOYALTY else 0,
        }
        for c in rows
        if c.pk not in cancelled
    ]


def unbilled(establishment_ids, until, *, without_charges=(), without_invoices=()) -> dict:
    """Charges non facturées à une date, par devise (interface de la Comptabilité, 5.3)."""
    billed = Q(folio__invoice__isnull=False, folio__invoice__issue_date__lte=until) & ~Q(
        folio__invoice__in=without_invoices
    )
    rows = (
        Charge.objects.filter(
            stay__establishment_id__in=establishment_ids, operating_date__lte=until
        )
        .exclude(pk__in=without_charges)
        .exclude(billed)
        .values(currency=F("stay__reservation__currency"))
        .annotate(amount=Sum("total"))
    )
    return {row["currency"]: row["amount"] for row in rows}


def invoice(folio_id, *, held) -> Folio:
    """Facture du folio par le Socle depuis ses lignes ; les encaissements libres y sont affectés.

    Un folio facturé est fermé (RG-FOL-04). Un folio vide se ferme sans facture.
    """
    from . import loyalty

    with transaction.atomic():
        folio = _open_folio(folio_id)
        stay = folio.stay
        reservation = stay.reservation
        language = languages.of(folio.payer, stay.establishment)
        lines = _lines(folio, language)
        total = sum((Decimal(line["total"]) for line in lines), Decimal(0))
        if total < 0:
            raise Refused(
                "Le folio est négatif : transférez ou corrigez les charges avant de facturer.",
                code="FOLIO_NEGATIF",
            )
        if lines and total > 0:
            draft = invoices.create_from_lines(
                establishment_id=stay.establishment_id,
                customer_id=folio.payer_id,
                currency=reservation.currency,
                lines=lines,
                origin_type=FOLIO_ORIGIN,
                origin_id=str(folio.pk),
                language=language,
                charges_posted=True,
                loyalty_ref=loyalty.ref_of(folio),
            )
            issued = invoices.issue(draft.pk, held=held)
            for payment in _payments(folio):
                if payments.available(payment) > 0 and payments.balance_due(issued) > 0:
                    payments.allocate(payment.pk, [{"invoice_id": issued.pk}])
                    issued.refresh_from_db()
            folio.invoice = issued
        folio.status = Folio.Status.INVOICED
        folio.invoiced_at = timezone.now()
        folio.save()
        audit.record(
            "folio.invoice",
            folio,
            after={
                "invoice": folio.invoice.number if folio.invoice_id else None,
                "total": str(total),
            },
        )
        events.emit("folio.changed", payload={"folio_id": str(folio.pk)})
    return folio


def settle_for_departure(stay, *, held, allow_unpaid=False, may_allow=False, reason="") -> None:
    """Au départ (7.5, RG-SEJ-03) : solde nul, sinon autorisation d'un responsable avec motif.

    Chaque folio ouvert est ensuite facturé ; un départ non soldé laisse une créance suivie
    par le Socle (facture due du payeur).
    """
    open_folios = list(stay.folios.filter(status=Folio.Status.OPEN).order_by("sequence"))
    due = {f.sequence: balance(f) for f in open_folios}
    # Compte société (9.2) : dans son plafond, elle paiera sa facture à l'échéance.
    owing = {
        f.sequence: due[f.sequence]
        for f in open_folios
        if due[f.sequence] > 0 and not accounts.covers(f.payer)
    }
    if owing:
        if not allow_unpaid:
            code = stay.reservation.currency
            listed = ", ".join(f"folio {k} : {v:.2f} {code}" for k, v in owing.items())
            raise Refused(
                f"Solde à régler : {listed}. Encaissez ou faites autoriser un départ non soldé.",
                code="SOLDE_NON_NUL",
            )
        reason = (reason or "").strip()
        if not may_allow or not reason:
            raise Refused(
                "Un départ non soldé exige un responsable et un motif.",
                code="DEPART_NON_SOLDE_REFUSE",
            )
        audit.record(
            "stay.unpaid_departure",
            stay.reservation,
            after={"owing": {str(k): str(v) for k, v in owing.items()}, "reason": reason},
        )
    for folio in open_folios:
        invoice(folio.pk, held=held)


def pending_nights(stay) -> Decimal:
    """Nuitées du séjour pas encore postées : elles le seront au départ (ou à la clôture)."""
    reservation = stay.reservation
    if reservation.status != Reservation.Status.CHECKED_IN:
        return Decimal(0)
    posted = stay.charges.filter(origin=Origin.NIGHT).values_list("night_date", flat=True)
    rows = reservation.nights.exclude(date__in=list(posted))
    return rows.aggregate(total=Sum("total"))["total"] or Decimal(0)


def summary(stay) -> list[dict]:
    """Folios du séjour, leurs charges et leur solde, pour l'écran.

    Le folio qui recevra les nuitées montre aussi celles qui restent à poster.
    """
    rows = list(stay.folios.select_related("payer", "invoice").order_by("sequence"))
    nights_to = None
    if stay.reservation.status == Reservation.Status.CHECKED_IN:
        routed = [f for f in rows if f.status == Folio.Status.OPEN and Kind.NIGHT in f.routes]
        opened = [f for f in rows if f.status == Folio.Status.OPEN]
        nights_to = (routed or opened or [None])[0]
    pending = pending_nights(stay)
    return [
        {
            "folio": folio,
            "charges": list(folio.charges.order_by("operating_date", "created_at")),
            "charged": charged(folio),
            "credit": Decimal(0) if folio.invoice_id else credit(folio),
            "balance": balance(folio),
            "pending": pending
            if nights_to is not None and folio.pk == nights_to.pk
            else Decimal(0),
        }
        for folio in rows
    ]
