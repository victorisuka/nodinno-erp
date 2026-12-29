"""Ce que l'hôtel sait du passage d'un client, pour la relation client (spécifications du CRM, 3.2).

Le CRM ne lit pas les tables du PMS : il demande les faits d'une réservation, tels qu'ils sont
aujourd'hui. La même lecture sert au fil de l'eau et à la reconstruction. Aucun montant ici :
seules les factures du Socle en donnent.
"""

from zoneinfo import ZoneInfo

from ..models import BookingSource, Charge, Folio, Occupant, Reservation, RoomType, Stay

Status = Reservation.Status
SOURCES = BookingSource.Category.values  # Sortes de vente d'une réservation.


def reservation_ids(establishment_id):
    return Reservation.objects.filter(establishment_id=establishment_id).values_list(
        "pk", flat=True
    )


def of_reservation(reservation_id) -> list[dict]:
    row = (
        Reservation.objects.select_related("establishment", "stay", "source").filter(
            pk=reservation_id
        )
    ).first()
    if row is None:
        return []
    zone = ZoneInfo(row.establishment.timezone)

    def fact(kind, day, **more):
        return {
            "kind": kind,
            "customer_id": row.customer_id,
            "establishment_id": row.establishment_id,
            "occurred_on": day,
            "starts_on": row.arrival,
            "ends_on": row.departure,
            "reference": row.number,
            **more,
        }

    found = [fact("reservation", row.created_at.astimezone(zone).date())]
    if row.status == Status.CANCELLED:
        moment = row.cancelled_at or row.updated_at
        found.append(fact("cancellation", moment.astimezone(zone).date()))
    elif row.status == Status.NO_SHOW:
        found.append(fact("no_show", row.arrival))
    elif row.status in (Status.CHECKED_IN, Status.CHECKED_OUT):
        # Chaque personne logée a séjourné, quel que soit le payeur.
        payer_id = _payer_of_nights(row.stay)
        for person in row.stay.occupants.order_by("-primary", "created_at"):
            found.append(
                fact(
                    "stay",
                    row.arrival,
                    customer_id=person.customer_id,
                    main=person.primary,
                    done=row.status == Status.CHECKED_OUT,
                    nights=(row.departure - row.arrival).days,
                    origin=row.source.category,
                    item_ref=str(row.room_type_id),
                    payer_id=None if payer_id == person.customer_id else payer_id,
                )
            )
    return found


def _payer_of_nights(stay):
    """Client du folio qui reçoit les nuits : celui que le routage désigne, sinon le premier."""
    folios = list(stay.folios.order_by("sequence"))
    routed = [folio for folio in folios if Charge.Kind.NIGHT in folio.routes]
    found = (routed or folios)[:1]
    return found[0].payer_id if found else None


def room_types(establishment_ids) -> list[dict]:
    """Types de chambre de ces hôtels, retirés compris : des clients y ont dormi."""
    rows = RoomType.objects.filter(establishment_id__in=establishment_ids)
    return list(
        rows.order_by("establishment__name", "display_order", "name").values(
            "id", "name", "establishment__name"
        )
    )


def in_house(establishment_id) -> list[tuple]:
    """Personnes logées en ce moment : (client, numéro de réservation, chambre)."""
    rows = Occupant.objects.filter(
        stay__establishment_id=establishment_id, stay__reservation__status=Status.CHECKED_IN
    )
    return list(
        rows.order_by("-primary", "created_at").values_list(
            "customer_id", "stay__reservation__number", "stay__reservation__room__number"
        )
    )


def leaving(establishment_id, day) -> list[tuple]:
    """Personnes encore logées dont le départ est prévu ce jour, ou déjà passé :
    (client, numéro de réservation, chambre)."""
    rows = Occupant.objects.filter(
        stay__establishment_id=establishment_id,
        stay__reservation__status=Status.CHECKED_IN,
        stay__reservation__departure__lte=day,
    )
    return list(
        rows.order_by("-primary", "created_at").values_list(
            "customer_id", "stay__reservation__number", "stay__reservation__room__number"
        )
    )


def folio_guest(folio_id):
    """Le client logé dont ce folio porte les charges, même si une société les paie."""
    folio = Folio.objects.filter(pk=folio_id).select_related("stay__reservation").first()
    return folio.stay.reservation.customer_id if folio else None


def folio_stay(folio_id) -> dict | None:
    """Le séjour de ce folio : terminé ou non, son départ et la sorte de vente."""
    folio = Folio.objects.filter(pk=folio_id).select_related("stay__reservation__source").first()
    if folio is None:
        return None
    row = folio.stay.reservation
    return {
        "done": row.status == Status.CHECKED_OUT,
        "departure": row.departure,
        "source": row.source.category,
    }


def folio_ids(reservation_id) -> list[str]:
    rows = Folio.objects.filter(stay__reservation=reservation_id)
    return [str(pk) for pk in rows.values_list("pk", flat=True)]


def stay_guest(stay_id):
    stay = Stay.objects.filter(pk=stay_id).select_related("reservation").first()
    return stay.reservation.customer_id if stay else None


def quoted(code) -> int:
    """Réservations qui portent ce code de campagne et tiennent toujours."""
    return (
        Reservation.objects.filter(campaign_code__iexact=code)
        .exclude(status__in=[Status.CANCELLED, Status.OPTION])
        .count()
    )


def next_arrival(customer_id, establishment_ids, today) -> dict | None:
    """Prochaine arrivée attendue dans ces établissements."""
    row = (
        Reservation.objects.filter(
            customer_id=customer_id,
            establishment_id__in=establishment_ids,
            arrival__gte=today,
            status__in=[Status.OPTION, Status.CONFIRMED],
        )
        .select_related("establishment")
        .order_by("arrival", "number")
        .first()
    )
    if row is None:
        return None
    return {
        "id": row.pk,
        "number": row.number,
        "establishment_id": row.establishment_id,
        "establishment": row.establishment.name,
        "arrival": row.arrival,
        "departure": row.departure,
    }
