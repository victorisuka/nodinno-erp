"""Séjours vus du restaurant et de la blanchisserie : imputation sur chambre, et repas compris
(POS, section 7 ; V-L6 ; BL-L3).

Ces modules ne connaissent du séjour que ce qu'il faut pour reconnaître la personne : chambre,
noms, dates, et si l'imputation est permise. Ni pièce d'identité, ni solde, ni plafond.
"""

import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.services import audit
from apps.socle.models import Customer
from apps.socle.services import customers, money
from apps.socle.services.credit import situation

from ..models import Charge, Folio, MealUse, RatePlan, Reservation, Room, Stay
from . import credit, folios, rooms

Charging = Stay.RoomCharges
Meal = RatePlan.Meal
LISTED = 20
MESSAGES = {
    "IMPUTATION_BLOQUEE": "L'hôtel a bloqué l'imputation pour ce séjour : autre moyen de paiement.",
    "PLAFOND_ATTEINT": "Le plafond de crédit est atteint : autre moyen de paiement, ou accord "
    "d'un responsable de l'hôtel.",
}


def _refuse(code):
    raise Refused(MESSAGES[code], code=code)


# Réglage du séjour par la réception.


def set_charging(reservation_id, mode, *, reason="", may_exceed=False) -> Stay:
    """Permise, bloquée, ou permise au-delà du plafond avec l'accord d'un responsable (7.2)."""
    reason = (reason or "").strip()
    with transaction.atomic():
        Reservation.objects.select_for_update().get(pk=reservation_id)
        stay = folios._stay(reservation_id)
        if mode == Charging.OVER_LIMIT:
            if not may_exceed:
                raise PermissionRefused("Dépasser le plafond exige un responsable.")
            if not reason:
                raise Refused("Indiquez le motif de cet accord.", code="MOTIF_OBLIGATOIRE")
        before = stay.room_charges
        stay.room_charges, stay.room_charges_reason = mode, reason
        stay.save(update_fields=["room_charges", "room_charges_reason"])
        audit.record(
            "stay.room_charges",
            stay.reservation,
            before={"mode": before},
            after={"mode": mode, "reason": reason},
        )
    return stay


# Recherche.


def room_number(hotel_id, number) -> str | None:
    """Chambre en service, quelle que soit la casse saisie."""
    rows = Room.objects.filter(
        establishment_id=hotel_id, status=Room.Status.ACTIVE, number__iexact=number
    )
    return rows.values_list("number", flat=True).first()


def _present(hotel_id):
    return Stay.objects.filter(
        establishment_id=hotel_id, reservation__status=Reservation.Status.CHECKED_IN
    ).select_related("reservation__room", "reservation__plan", "reservation__customer")


def find(hotel_id, query) -> list[dict]:
    """Clients installés, par numéro de chambre ou par nom."""
    query = (query or "").strip()
    if not query:
        return []
    found = Q(reservation__room__number__iexact=query)
    if len(query) >= 2:
        people = customers.search(query).values("pk")
        found |= Q(reservation__customer__in=people) | Q(occupants__customer__in=people)
    rows = _present(hotel_id).filter(found).distinct().order_by("reservation__room__number")
    return [describe(stay) for stay in rows[:LISTED]]


def known(stay_id, hotel_id) -> dict:
    """Un client installé, avec qui paie et sa réservation, pour un dépôt de linge."""
    stay = _present(hotel_id).filter(pk=stay_id).first()
    if stay is None:
        raise Refused(
            "Ce séjour est terminé : choisissez le client extérieur.", code="SEJOUR_INACTIF"
        )
    return {
        **describe(stay),
        "reservation_id": stay.reservation_id,
        "customer_id": stay.reservation.customer_id,
    }


def _names(stay) -> str:
    people = [
        row.customer for row in stay.occupants.select_related("customer").order_by("-primary", "id")
    ]
    return ", ".join(p.display_name for p in people or [stay.reservation.customer])


def describe(stay) -> dict:
    reservation = stay.reservation
    return {
        "stay_id": stay.pk,
        "room": reservation.room.number if reservation.room_id else "",
        "names": _names(stay),
        "arrival": reservation.arrival,
        "departure": reservation.departure,
        "refusal": _refusal(stay),
        "meals": rights(stay),
    }


def _payer(stay) -> Customer:
    """Payeur du folio qui recevrait la charge, sans ouvrir de folio."""
    opened = list(
        stay.folios.filter(status=Folio.Status.OPEN).select_related("payer").order_by("sequence")
    )
    routed = [f for f in opened if Charge.Kind.SERVICE in (f.routes or [])]
    chosen = routed or opened
    if chosen:
        return chosen[0].payer
    return Customer.objects.get(pk=folios._default_payer(stay.reservation))


def _refusal(stay) -> str:
    if stay.room_charges == Charging.BLOCKED:
        return "IMPUTATION_BLOQUEE"
    if stay.room_charges == Charging.OVER_LIMIT:
        return ""
    try:
        state = situation(_payer(stay))
    except Refused:  # Taux absent : l'imputation elle-même le dira.
        return ""
    return "PLAFOND_ATTEINT" if state and state["available"] <= 0 else ""


def installed(stay_id, hotel_id) -> Stay:
    """Séjour encore ouvert, verrouillé : un départ au même moment attend, ou l'emporte."""
    stay = Stay.objects.get(pk=stay_id, establishment_id=hotel_id)
    reservation = Reservation.objects.select_for_update().get(pk=stay.reservation_id)
    if reservation.status != Reservation.Status.CHECKED_IN:
        raise Refused("Ce séjour est terminé : autre moyen de paiement.", code="SEJOUR_INACTIF")
    return _present(hotel_id).get(pk=stay.pk)


# Imputation (7.1).


def post(stay_id, *, hotel_id, currency, lines, origin=Charge.Origin.POS) -> dict:
    """Poste une addition ou un ticket sur le folio, article par article. Dans une transaction.

    Séjour et plafond sont contrôlés ici, au moment exact (RG-IMP-01) ; la date est celle
    d'exploitation de l'hôtel (RG-IMP-05).
    """
    stay = installed(stay_id, hotel_id)
    if stay.room_charges == Charging.BLOCKED:
        _refuse("IMPUTATION_BLOQUEE")
    folio = folios._open_folio(folios._target(stay, Charge.Kind.SERVICE).pk)
    # Verrouillé : deux additions au même moment ne dépassent pas ensemble le plafond.
    payer = Customer.objects.select_for_update().get(pk=folio.payer_id)
    charge = None
    for line in lines:
        line = money.convert_line(line, currency, stay.reservation.currency)
        charge = folios._post(
            stay,
            folio,
            kind=Charge.Kind.SERVICE,
            origin=origin,
            reference=line["reference"],
            label=line["label"][:200],
            family=line["family"],
            quantity=line["quantity"],
            unit_price=line["unit_ht"],
            total_ht=line["total_ht"],
            total=line["total"],
            taxes=folios._taxes(line["taxes"]),
        )
    accepted = stay.room_charges == Charging.OVER_LIMIT
    try:
        credit.check(
            payer,
            target=charge,
            accept=accepted,
            may_exceed=accepted,
            reason=stay.room_charges_reason,
        )
    except Refused as error:
        if error.detail.code != "PLAFOND_DEPASSE":
            raise
        _refuse("PLAFOND_ATTEINT")  # Sans les montants : le serveur ne les voit pas.
    return {**describe(stay), "day": charge.operating_date}


def _present_copy(charge) -> Charge | None:
    """Où la charge se trouve après d'éventuels transferts ; None si elle est déjà annulée."""
    while reversal := charge.reversals.first():
        if reversal.origin != Charge.Origin.TRANSFER:
            return None
        charge = Charge.objects.get(
            origin=Charge.Origin.TRANSFER, reference=str(charge.pk), reverses=None
        )
    return charge


def reverse(stay_id, *, references, reason, origin=Charge.Origin.POS) -> None:
    """Charges inverses, là où elles sont, tant que leur folio n'est pas facturé (7.4)."""
    stay = Stay.objects.get(pk=stay_id)
    Reservation.objects.select_for_update().get(pk=stay.reservation_id)
    rows = Charge.objects.filter(stay=stay, origin=origin, reference__in=references)
    for posted in rows.order_by("created_at"):
        charge = _present_copy(posted)
        if charge is None:
            continue
        folio = _still_open(charge)
        folios._reverse(charge, folio, origin=Charge.Origin.CORRECTION, reason=reason)


def _still_open(charge) -> Folio:
    folio = Folio.objects.select_for_update().get(pk=charge.folio_id)
    if folio.status != Folio.Status.OPEN:
        raise Refused(
            "Le folio est déjà facturé : la réception corrige par un avoir.",
            code="FOLIO_FACTURE",
        )
    return folio


def reduce(stay_id, *, posted, origin, currency, line, reason) -> None:
    """Réduction d'une charge déjà postée : une charge négative, sur le folio où elle se trouve.

    `posted` : référence de la charge réduite ; `line` : montants positifs, déjà calculés.
    """
    stay = Stay.objects.get(pk=stay_id)
    Reservation.objects.select_for_update().get(pk=stay.reservation_id)
    charge = _present_copy(Charge.objects.get(stay=stay, origin=origin, reference=posted))
    if charge is None:
        raise Refused("Cette charge est déjà annulée.", code="CHARGE_ANNULEE")
    folio = _still_open(charge)
    line = money.convert_line(line, currency, stay.reservation.currency)
    folios._post(
        stay,
        folio,
        kind=Charge.Kind.ADJUSTMENT,
        origin=origin,
        reference=line["reference"],
        label=line["label"][:200],
        family=charge.family,
        quantity=1,
        unit_price=-line["total_ht"],
        total_ht=-line["total_ht"],
        total=-line["total"],
        taxes=folios._negated(folios._taxes(line["taxes"])),
        reason=reason[:200],
    )


# Repas compris (7.5).


def _meals(reservation) -> list[str]:
    """Copiés du plan à la confirmation ; avant ce lot, ceux que le plan porte aujourd'hui."""
    return reservation.policy.get("meals", reservation.plan.meals)


def _served(reservation, meal, day) -> bool:
    """Le petit-déjeuner suit la nuit ; les autres repas vont avec la nuit qui vient."""
    if meal == Meal.BREAKFAST:
        return reservation.arrival < day <= reservation.departure
    return reservation.arrival <= day < reservation.departure


def rights(stay, day=None) -> list[dict]:
    """Droits du jour. Le jour est celui de l'horloge : une clôture faite tard dans la matinée
    ne prive personne de son petit-déjeuner."""
    day = day or rooms.clock_day(stay.establishment_id)
    reservation = stay.reservation
    people = reservation.adults + len(reservation.children_ages)
    used = MealUse.objects.filter(stay=stay, day=day, released_at=None)
    result = []
    for meal in Meal.values:
        if meal in _meals(reservation) and _served(reservation, meal, day):
            result.append(
                {"meal": meal, "total": people, "left": people - used.filter(meal=meal).count()}
            )
    return result


def use(stay_id, *, hotel_id, meal, count) -> list[str]:
    """Consomme des droits : un par personne et par jour (RG-IMP-07). Dans une transaction."""
    stay = installed(stay_id, hotel_id)
    day: datetime.date = rooms.clock_day(stay.establishment_id)
    right = next((row for row in rights(stay, day) if row["meal"] == meal), None)
    name = Meal(meal).label.lower()
    if right is None:
        raise Refused(
            f"Aucun {name} n'est compris aujourd'hui pour ce séjour.", code="REPAS_NON_COMPRIS"
        )
    if count > right["left"]:
        raise Refused(
            f"Il reste {right['left']} {name}(s) compris aujourd'hui pour ce séjour.",
            code="REPAS_DEJA_PRIS",
        )
    taken = set(
        MealUse.objects.filter(stay=stay, day=day, meal=meal, released_at=None).values_list(
            "person", flat=True
        )
    )
    free = [n for n in range(1, right["total"] + 1) if n not in taken][:count]
    return [
        str(MealUse.objects.create(stay=stay, day=day, meal=meal, person=person).pk)
        for person in free
    ]


def release(use_ids) -> None:
    """Rend les droits : la ligne n'est finalement pas comprise."""
    MealUse.objects.filter(pk__in=use_ids, released_at=None).update(released_at=timezone.now())
