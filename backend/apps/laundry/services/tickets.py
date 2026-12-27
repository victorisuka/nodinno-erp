"""Tickets du linge des clients (EF-LAU-03, 7.2 à 7.6 et 12.4).

Le prix et la taxe se copient au dépôt. À la confirmation, le ticket va sur la chambre, où
l'hébergement contrôle le séjour et le plafond, ou se paie directement par une facture du Socle.
Il ne produit jamais les deux (RG-BLA-02).
"""

import re
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.models import Establishment
from apps.core.services import (
    audit,
    domain_events,
    files,
    notifications,
    parameters,
    sequences,
    uploads,
)
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Customer
from apps.socle.services import customers, invoices, money, payments, taxes

from ..models import Article, ListStatus, Service, Ticket, TicketLine, TicketPhoto
from . import common

VIEW, CREATE = "laundry_ticket.view", "laundry_ticket.create"
HAND_OVER, ADJUST = "laundry_ticket.hand_over", "laundry_ticket.adjust"
SEQUENCE = ORIGIN = "laundry_ticket"
# Origine de la charge dans l'hébergement.
CHARGE = "blanchisserie"
CUTOFF, EXPRESS = "laundry.cutoff_time", "laundry.express_percent"
EXPRESS_HOURS, INCLUDED = "laundry.express_hours", "laundry.prices_include_tax"
CLAIM_CAP, UNCLAIMED_DAYS = "laundry.claim_cap", "laundry.unclaimed_days"
Status, Settlement = Ticket.Status, Ticket.Settlement
STEP, ZERO, MAX_PHOTOS = Decimal("0.0001"), Decimal(0), 20
TEXTS = ("colour", "brand", "condition")


# Lecture.


def pieces(ticket) -> int:
    return sum(line.quantity for line in ticket.lines.all() if not line.withdrawn)


def is_late(ticket) -> bool:
    waiting = (Status.DEPOSITED, Status.CONFIRMED, Status.PROCESSING, Status.DISPUTED)
    return ticket.status in waiting and ticket.promised_at < timezone.now()


def unclaimed_since(establishment_id) -> datetime:
    return timezone.now() - timedelta(days=parameters.get(UNCLAIMED_DAYS, establishment_id))


def pending(establishment_id) -> list[str]:
    rows = Ticket.objects.filter(establishment_id=establishment_id).exclude(status__in=Ticket.OVER)
    return [f"Ticket de linge {row}" for row in rows.order_by("number")]


def cutoff(establishment_id) -> time | None:
    """Heure limite de dépôt ; vide ou illisible : aucune."""
    value = parameters.get(CUTOFF, establishment_id).strip()
    if not re.fullmatch(r"([01]?\d|2[0-3])[:hH][0-5]\d", value):
        return None
    hours, minutes = re.split(r"[:hH]", value)
    return time(int(hours), int(minutes))


def options(establishment_id) -> dict:
    limit = cutoff(establishment_id)
    return {
        "currency": Establishment.objects.get(pk=establishment_id).main_currency,
        "prices_include_tax": parameters.get(INCLUDED, establishment_id),
        "cutoff": f"{limit:%H:%M}" if limit else None,
        "express_percent": parameters.get(EXPRESS, establishment_id),
        "express_hours": parameters.get(EXPRESS_HOURS, establishment_id),
        "claim_cap": parameters.get(CLAIM_CAP, establishment_id),
        "stays": common.stays(establishment_id) is not None,
    }


def find_stays(establishment_id, query) -> list[dict]:
    hotel = common.stays(establishment_id)
    return hotel.find(establishment_id, query) if hotel else []


def find_customers(query) -> list[Customer]:
    """Client extérieur. Le client de passage n'est le nom de personne."""
    if len(query.strip()) < 2:
        return []
    rows = customers.search(query).filter(walk_in_establishment=None)
    return list(rows.order_by("search_text")[:20])


# Prix et heure promise.


def _priced(establishment, customer_id, rows, *, express, currency, included, own_price=False):
    """Lignes d'un ticket au tarif du moment ; `own_price` : un responsable corrige un prix."""
    if not rows:
        raise Refused("Indiquez au moins un article.", code="LIGNES_OBLIGATOIRES")
    ids = {row["article_id"] for row in rows}
    found = {
        article.pk: article
        for article in Article.objects.filter(
            establishment=establishment, pk__in=ids, status=ListStatus.ACTIVE
        ).prefetch_related("prices")
    }
    result = []
    for row in rows:
        article = found.get(row["article_id"])
        price = article and next(
            (p for p in article.prices.all() if p.service == row["service"]), None
        )
        if price is None:
            raise Refused("Article ou service inconnu au tarif.", code="ELEMENT_INCONNU")
        unit = price.price * (100 + express) / 100
        if own_price and row.get("unit_price") is not None:
            unit = row["unit_price"]
        result.append(
            {
                "article": article,
                "name": article.name,
                "service": price.service,
                "sales_family": article.sales_family,
                "delay_hours": price.delay_hours,
                "quantity": row["quantity"],
                "unit_price": money.quantize(unit, currency),
                **{field: common.text(row.get(field)) for field in TEXTS},
            }
        )
    computed = taxes.calculate(
        [
            taxes.Line(
                quantity=row["quantity"], unit_price=row["unit_price"], family=row["sales_family"]
            )
            for row in result
        ],
        establishment_id=establishment.pk,
        currency=currency,
        on_date=common.today(establishment.pk),
        customer_id=customer_id,
        prices_include_tax=included,
    )["lines"]
    for row, amounts in zip(result, computed, strict=True):
        row["total_ht"], row["total"] = amounts["total_ht"], amounts["total"]
        row["unit_ht"] = (amounts["total_ht"] / row["quantity"]).quantize(STEP)
        row["taxes"] = [
            {**tax, "rate": str(tax["rate"]), "amount": str(tax["amount"])}
            for tax in amounts["taxes"]
        ]
    return result


def promise(establishment, rows, *, express) -> datetime | None:
    """Retour calculé (7.2) : l'article le plus long, compté depuis le dépôt ; après l'heure limite,
    depuis cette heure le lendemain. L'express part tout de suite ; sans délai express réglé,
    l'heure se saisit."""
    now = timezone.now()
    if express:
        hours = parameters.get(EXPRESS_HOURS, establishment.pk)
        return now + timedelta(hours=hours) if hours else None
    zone, limit = common.zone(establishment), cutoff(establishment.pk)
    start = now.astimezone(zone)
    if limit and start.time() > limit:
        start = datetime.combine(start.date() + timedelta(days=1), limit, tzinfo=zone)
    # En temps universel : un changement d'heure ne raccourcit pas le délai.
    elapsed = timedelta(hours=max(row["delay_hours"] for row in rows))
    return start.astimezone(now.tzinfo) + elapsed


def beyond_departure(ticket) -> bool:
    """RG-BLA-04 : promis après le jour du départ."""
    if ticket.departure is None:
        return False
    zone = common.zone(ticket.establishment)
    return ticket.promised_at.astimezone(zone).date() > ticket.departure


def _owner(ticket, stay_id, customer_id) -> None:
    here = ticket.establishment_id
    if stay_id:
        hotel = common.stays(here)
        if hotel is None:
            raise Refused("L'hébergement n'est pas actif ici.", code="SEJOUR_NON_IMPUTABLE")
        stay = hotel.known(stay_id, here)
        ticket.stay_ref, ticket.reservation_ref = stay_id, stay["reservation_id"]
        ticket.room, ticket.guest = stay["room"], stay["names"][:300]
        ticket.departure, ticket.customer_id = stay["departure"], stay["customer_id"]
        return
    customer = Customer.objects.filter(
        pk=customer_id, walk_in_establishment=None, status=Customer.Status.ACTIVE
    ).first()
    if customer is None:
        raise Refused("Choisissez la chambre ou le client.", code="CLIENT_OBLIGATOIRE")
    ticket.stay_ref = ticket.reservation_ref = ticket.departure = None
    ticket.customer, ticket.room, ticket.guest = customer, "", customer.display_name[:300]


def _fill(ticket, values) -> list[dict]:
    """Remplit le ticket sans l'enregistrer ; renvoie ses lignes calculées."""
    place = ticket.establishment
    _owner(ticket, values.get("stay_id"), values.get("customer_id"))
    ticket.currency = place.main_currency
    ticket.prices_include_tax = parameters.get(INCLUDED, place.pk)
    ticket.express = values.get("express", False)
    ticket.express_percent = parameters.get(EXPRESS, place.pk) if ticket.express else 0
    rows = _priced(
        place,
        ticket.customer_id,
        values["lines"],
        express=ticket.express_percent,
        currency=ticket.currency,
        included=ticket.prices_include_tax,
    )
    ticket.total_ht = sum((row["total_ht"] for row in rows), ZERO)
    ticket.total = sum((row["total"] for row in rows), ZERO)
    ticket.promised_at = values.get("promised_at") or promise(place, rows, express=ticket.express)
    ticket.instructions = common.text(values.get("instructions"))
    ticket.announced = values.get("announced")
    return rows


def preview(establishment_id, **values) -> dict:
    """Prix et heure à proposer au client, avant d'enregistrer."""
    ticket = Ticket(establishment=Establishment.objects.get(pk=establishment_id))
    rows = _fill(ticket, values)
    return {
        "currency": ticket.currency,
        "total_ht": ticket.total_ht,
        "total": ticket.total,
        "lines": [{"unit_price": row["unit_price"], "total": row["total"]} for row in rows],
        "promised_at": ticket.promised_at,
        "after_departure": bool(ticket.promised_at) and beyond_departure(ticket),
    }


def _promised(value) -> None:
    if value is None:
        raise Refused("Indiquez l'heure promise au client.", code="RETOUR_OBLIGATOIRE")
    if value <= timezone.now():
        raise Refused("L'heure promise est à venir.", code="RETOUR_OBLIGATOIRE")


def _write_lines(ticket, rows) -> None:
    first = ticket.lines.count() + 1
    for position, row in enumerate(rows, start=first):
        TicketLine.objects.create(ticket=ticket, position=position, **row)


def _trace(ticket) -> dict:
    return {
        "number": ticket.number,
        "room": ticket.room,
        "promised_at": ticket.promised_at.isoformat(),
        "total": str(ticket.total),
        "lines": [
            f"{row.quantity} × {row.name}, {row.service} : {row.total}"
            for row in ticket.lines.filter(withdrawn=False).order_by("position")
        ],
    }


# Dépôt.


def create(establishment_id, *, gesture_id, **values) -> Ticket:
    with transaction.atomic():
        known = Ticket.objects.filter(
            establishment_id=establishment_id, gesture_id=gesture_id
        ).first()
        if known:
            return known
        ticket = Ticket(
            establishment=Establishment.objects.get(pk=establishment_id),
            gesture_id=gesture_id,
            created_by_id=current().user_id,
        )
        rows = _fill(ticket, values)
        _promised(ticket.promised_at)
        ticket.number = sequences.take(establishment_id, SEQUENCE)[0]
        ticket.save()
        _write_lines(ticket, rows)
        audit.record("laundry_ticket.create", ticket, after=_trace(ticket))
        common.changed()
    return ticket


def _at(ticket_id, statuses, expected_version=None) -> Ticket:
    ticket = (
        Ticket.objects.select_for_update(of=("self",))
        .select_related("establishment")
        .get(pk=ticket_id)
    )
    if expected_version is not None and ticket.version != expected_version:
        raise VersionConflict
    if ticket.status not in statuses:
        raise Refused(
            "Ce ticket n'est plus à cette étape. Rechargez la page.", code="TICKET_AVANCE"
        )
    return ticket


def _saved(ticket, action, **trace) -> Ticket:
    ticket.version += 1
    ticket.save()
    audit.record(f"laundry_ticket.{action}", ticket, **trace)
    common.changed()
    return ticket


def update(ticket_id, *, expected_version, **values) -> Ticket:
    """Avant la confirmation : client, articles, heure."""
    with transaction.atomic():
        found = Ticket.objects.get(pk=ticket_id)
        if found.status != Status.DEPOSITED and found.version == expected_version:
            raise Refused(
                "Ce ticket est confirmé : un responsable le corrige, avec un motif.",
                code="TICKET_CONFIRME",
            )
        ticket = _at(ticket_id, (Status.DEPOSITED,), expected_version)
        before = _trace(ticket)
        rows = _fill(ticket, values)
        _promised(ticket.promised_at)
        ticket.lines.all().delete()
        _write_lines(ticket, rows)
        ticket.version += 1
        ticket.save()
        audit.record("laundry_ticket.edit", ticket, before=before, after=_trace(ticket))
        common.changed()
    return ticket


def add_photo(ticket_id, content) -> TicketPhoto:
    """Au dépôt, l'état du linge ; ensuite, le dommage."""
    body, content_type, extension = uploads.checked(content)
    if content_type != "image/jpeg":
        raise Refused("Choisissez une photo (JPEG ou PNG).", code="FICHIER_INVALIDE")
    with transaction.atomic():
        live = [status for status in Status if status not in Ticket.OVER]
        ticket = _at(ticket_id, live)
        if ticket.photos.count() >= MAX_PHOTOS:
            raise Refused(f"Un ticket porte au plus {MAX_PHOTOS} photos.", code="TROP_DE_DOCUMENTS")
        deposit = ticket.status in (Status.DEPOSITED, Status.CONFIRMED)
        photo = TicketPhoto.objects.create(
            ticket=ticket,
            moment=TicketPhoto.Moment.DEPOSIT if deposit else TicketPhoto.Moment.CLAIM,
            file=files.store(body, name=f"{ticket.number}.{extension}", content_type=content_type),
            added_by_id=current().user_id,
        )
        common.changed()
    return photo


# Confirmation et facturation (7.4).


def _live(ticket) -> list[TicketLine]:
    return list(ticket.lines.filter(withdrawn=False).order_by("position"))


SERVICE_NAMES = {
    Service.WASH: "lavage",
    Service.IRON: "repassage",
    Service.DRY_CLEAN: "nettoyage à sec",
}


def label(ticket, line) -> str:
    return f"{line.name}, {SERVICE_NAMES[line.service]} (linge, ticket {ticket.number})"


def _post(ticket) -> None:
    """Sur la chambre : l'hébergement contrôle le séjour et le plafond, à cet instant."""
    lines = [line for line in _live(ticket) if line.total]
    if not lines:
        return
    hotel = common.stays(ticket.establishment_id)
    if hotel is None or ticket.stay_ref is None:
        raise Refused(
            "Ce client n'a pas de chambre à débiter : paiement direct.",
            code="SEJOUR_NON_IMPUTABLE",
        )
    try:
        hotel.post(
            ticket.stay_ref,
            hotel_id=ticket.establishment_id,
            currency=ticket.currency,
            origin=CHARGE,
            lines=[
                {
                    "reference": str(line.pk),
                    "label": label(ticket, line),
                    "family": line.sales_family,
                    "quantity": Decimal(line.quantity),
                    "unit_ht": line.unit_ht,
                    "total_ht": line.total_ht,
                    "total": line.total,
                    "taxes": line.taxes,
                }
                for line in lines
            ],
        )
    except Refused as error:  # RG-BLA-03 : le client paie alors directement.
        if error.detail.code in ("SEJOUR_INACTIF", "IMPUTATION_BLOQUEE"):
            raise Refused(str(error.detail), code="SEJOUR_NON_IMPUTABLE") from None
        raise


def _unpost(ticket, lines, reason) -> None:
    hotel = common.stays(ticket.establishment_id)
    if hotel is None:
        raise Refused("L'hébergement n'est pas actif ici.", code="SEJOUR_NON_IMPUTABLE")
    hotel.reverse(
        ticket.stay_ref, references=[str(line.pk) for line in lines], reason=reason, origin=CHARGE
    )


def confirm(
    ticket_id, *, expected_version, settlement, difference_answer="", late_accepted=False
) -> Ticket:
    """Le client accepte articles, prix et heure ; le ticket va sur la chambre, ou se paie."""
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.DEPOSITED,), expected_version)
        ticket.difference_answer = common.text(difference_answer)
        if ticket.announced not in (None, pieces(ticket)) and not ticket.difference_answer:
            raise Refused(
                f"La liste du client annonce {ticket.announced} pièce(s), vous en comptez "
                f"{pieces(ticket)} : appelez-le, puis notez sa réponse.",
                code="COMPTE_DIFFERENT",
            )
        _promised(ticket.promised_at)
        if ticket.stay_ref and (hotel := common.stays(ticket.establishment_id)):
            # Le départ a pu changer depuis le dépôt ; un séjour fini garde le sien.
            try:
                stay = hotel.known(ticket.stay_ref, ticket.establishment_id)
                ticket.departure = stay["departure"]
            except Refused:
                pass  # L'imputation le refusera ; un paiement direct reste possible.
        _accept_late(ticket, late_accepted)
        ticket.settlement, ticket.status = settlement, Status.CONFIRMED
        ticket.confirmed_at, ticket.confirmed_by_id = timezone.now(), current().user_id
        if settlement == Settlement.ROOM:
            _post(ticket)
        return _saved(
            ticket, "confirm", after={"settlement": settlement, "total": str(ticket.total)}
        )


def _accept_late(ticket, accepted) -> None:
    beyond = beyond_departure(ticket)
    if beyond and not accepted:
        raise Refused(
            f"Le linge reviendrait après le départ du client, le {ticket.departure:%d/%m/%Y} : "
            "il doit l'accepter.",
            code="RETOUR_APRES_DEPART",
        )
    ticket.late_accepted = beyond


def set_promise(ticket_id, *, expected_version, promised_at, late_accepted=False) -> Ticket:
    """L'heure change en accord avec le client ; ni les articles ni le prix ne bougent."""
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.CONFIRMED, Status.PROCESSING), expected_version)
        _promised(promised_at)
        before, ticket.promised_at = ticket.promised_at, promised_at
        _accept_late(ticket, late_accepted)
        return _saved(
            ticket,
            "promise",
            before={"promised_at": before.isoformat()},
            after={"promised_at": promised_at.isoformat()},
        )


BILLABLE = (Status.CONFIRMED, Status.PROCESSING, Status.READY, Status.DISPUTED)


def bill(ticket_id) -> Ticket:
    """Facture du Socle, au dépôt ou au retrait ; rejouée, elle n'en crée pas une autre."""
    with transaction.atomic():
        ticket = _at(ticket_id, BILLABLE)
        if ticket.settlement != Settlement.DIRECT:
            raise Refused("Ce ticket est sur la chambre du client.", code="TICKET_SUR_CHAMBRE")
        if ticket.invoice_id:
            return ticket
        if not ticket.total:
            raise Refused("Ce ticket est gratuit : rien à facturer.", code="RIEN_A_PAYER")
        draft = invoices.create_from_lines(
            establishment_id=ticket.establishment_id,
            customer_id=ticket.customer_id,
            currency=ticket.currency,
            lines=[
                {
                    "label": label(ticket, line),
                    "quantity": line.quantity,
                    "unit_price": line.unit_ht,
                    "family": line.sales_family,
                    "total_ht": line.total_ht,
                    "total": line.total,
                    "taxes": line.taxes,
                }
                for line in _live(ticket)
            ],
            origin_type=ORIGIN,
            origin_id=ticket.pk,
        )
        ticket.invoice = invoices.issue(draft.pk, held=None)
        return _saved(ticket, "bill", after={"invoice": ticket.invoice.number})


def due(ticket) -> Decimal | None:
    """Reste à payer d'un ticket réglé directement ; vide : pas encore facturé, ou sur chambre."""
    return payments.balance_due(ticket.invoice) if ticket.invoice_id else None


def correct(ticket_id, *, expected_version, lines, reason) -> Ticket:
    """RG-BLA-01 : un responsable retire les lignes et en écrit d'autres, avec un motif. Le séjour
    reçoit les charges inverses, puis les nouvelles."""
    reason = common.needed(reason, "Indiquez pourquoi le ticket change.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ticket = _at(
            ticket_id, (Status.CONFIRMED, Status.PROCESSING, Status.READY), expected_version
        )
        if ticket.invoice_id:
            raise Refused(
                "Ce ticket est facturé : ouvrez une réclamation, ou faites un avoir.",
                code="TICKET_FACTURE",
            )
        before, old = _trace(ticket), _live(ticket)
        rows = _priced(
            ticket.establishment,
            ticket.customer_id,
            lines,
            express=ticket.express_percent,
            currency=ticket.currency,
            included=ticket.prices_include_tax,
            own_price=True,
        )
        if ticket.settlement == Settlement.ROOM:
            _unpost(ticket, old, reason)
        for line in old:
            line.withdrawn = True
            line.save(update_fields=["withdrawn", "updated_at"])
        _write_lines(ticket, rows)
        ticket.total_ht = sum((row["total_ht"] for row in rows), ZERO)
        ticket.total = sum((row["total"] for row in rows), ZERO)
        if ticket.settlement == Settlement.ROOM:
            _post(ticket)
        return _saved(ticket, "correct", before=before, after={**_trace(ticket), "reason": reason})


def cancel(ticket_id, *, reason, may_adjust=False) -> Ticket:
    """Avant le traitement. Confirmé, il est déjà débité ou facturé : un responsable l'annule."""
    reason = common.needed(reason, "Indiquez pourquoi le ticket est annulé.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.DEPOSITED, Status.CONFIRMED))
        if ticket.status == Status.CONFIRMED:
            if not may_adjust:
                raise PermissionRefused("Seul un responsable annule un ticket confirmé.")
            if ticket.settlement == Settlement.ROOM:
                _unpost(ticket, _live(ticket), reason)
            elif ticket.invoice_id:
                invoices.credit(ticket.invoice_id, reason=reason)
        _close(ticket, Status.CANCELLED, reason=reason)
        return _saved(ticket, "cancel", after={"reason": reason})


def _close(ticket, status, **values) -> None:
    ticket.status = status
    ticket.closed_at, ticket.closed_by_id = timezone.now(), current().user_id
    for field, value in values.items():
        setattr(ticket, field, value)


# Traitement et remise (7.3).


def start(ticket_id, *, expected_version) -> Ticket:
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.CONFIRMED,), expected_version)
        ticket.status = Status.PROCESSING
        return _saved(ticket, "start")


def _event(ticket) -> dict:
    return {
        "ticket_id": str(ticket.pk),
        "number": ticket.number,
        "establishment_id": str(ticket.establishment_id),
        "reservation_id": str(ticket.reservation_ref) if ticket.reservation_ref else None,
        "room": ticket.room,
    }


def ready(ticket_id, *, expected_version, counted, storage="") -> Ticket:
    """Contrôlé et rangé : une pièce mêlée au linge de l'hôtel se voit au comptage (16.3)."""
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.PROCESSING,), expected_version)
        if counted != pieces(ticket):
            raise Refused(
                f"Le ticket compte {pieces(ticket)} pièce(s), vous en trouvez {counted} : "
                "cherchez, ou ouvrez une réclamation.",
                code="TICKET_INCOMPLET",
            )
        ticket.status, ticket.storage = Status.READY, common.text(storage)
        ticket.ready_at, ticket.ready_by_id = timezone.now(), current().user_id
        domain_events.publish("laundry.ticket_ready", _event(ticket), producer="laundry")
        return _saved(ticket, "ready", after={"storage": ticket.storage})


def _paid(ticket, note, may_adjust) -> None:
    """Réglé directement : facturé et payé, ou au compte d'une société, avant de partir."""
    if ticket.settlement != Settlement.DIRECT or not ticket.total:
        return
    if not ticket.invoice_id:
        raise Refused("Facturez le ticket avant de rendre le linge.", code="TICKET_NON_FACTURE")
    if payments.balance_due(ticket.invoice) <= 0:
        return
    if customers.credit_limit(ticket.customer) is not None or (may_adjust and note):
        return
    raise Refused(
        "La facture n'est pas payée : encaissez-la, ou demandez à un responsable de rendre le "
        "linge avec un motif.",
        code="TICKET_NON_REGLE",
    )


def hand_over(ticket_id, *, expected_version, handed_to, note="", may_adjust=False) -> Ticket:
    handed_to = common.needed(handed_to, "Indiquez à qui le linge est rendu.", "NOM_OBLIGATOIRE")
    note = common.text(note)
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.READY, Status.DISPUTED), expected_version)
        if ticket.claims.filter(outcome="").exists():
            raise Refused("Une réclamation attend une décision.", code="RECLAMATION_OUVERTE")
        _paid(ticket, note, may_adjust)
        _close(ticket, Status.HANDED_OVER, handed_to=handed_to, reason=note)
        domain_events.publish("laundry.ticket_handed_over", _event(ticket), producer="laundry")
        return _saved(ticket, "hand_over", after={"to": handed_to, "note": note})


def set_leaving(ticket_id, *, leaving, note="") -> Ticket:
    """Le client part avant la fin : attendre, expédier ou garder (16.3)."""
    with transaction.atomic():
        ticket = _at(ticket_id, [status for status in Status if status not in Ticket.OVER])
        ticket.leaving, ticket.leaving_note = leaving, common.text(note)
        return _saved(ticket, "leaving", after={"leaving": leaving, "note": ticket.leaving_note})


def give_up(ticket_id, *, reason) -> Ticket:
    """RG-BLA-06 : jamais réclamé, il suit la règle des objets trouvés."""
    reason = common.needed(reason, "Indiquez ce que devient le linge.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        ticket = _at(ticket_id, (Status.READY,))
        here = ticket.establishment_id
        if ticket.ready_at > unclaimed_since(here):
            raise Refused(
                f"Le linge se garde {parameters.get(UNCLAIMED_DAYS, here)} jours.",
                code="DELAI_NON_ECOULE",
            )
        if common.active(here, "pms"):
            from apps.pms.services import lost_items

            found = ", ".join(f"{line.quantity} × {line.name}" for line in _live(ticket))
            lost_items.register(
                establishment_id=here,
                description=f"Linge du ticket {ticket.number} : {found}",
                place="Blanchisserie",
                storage=ticket.storage,
            )
        _close(ticket, Status.UNCLAIMED, reason=reason)
        return _saved(ticket, "unclaimed", after={"reason": reason})


# Alertes.


def warn_unclaimed() -> int:
    """Signale une fois le linge prêt que personne ne vient chercher."""
    count = 0
    with transaction.atomic():
        rows = Ticket.objects.filter(status=Status.READY, unclaimed_warned_at=None)
        for ticket in rows.select_for_update(skip_locked=True):
            here = ticket.establishment_id
            if ticket.ready_at > unclaimed_since(here) or not common.active(here, "laundry"):
                continue
            notifications.notify_holders(
                HAND_OVER, here, "laundry.ticket_unclaimed", number=ticket.number
            )
            ticket.unclaimed_warned_at = timezone.now()
            ticket.save(update_fields=["unclaimed_warned_at", "updated_at"])
            count += 1
    return count


def on_departure(event) -> None:
    """Le client est parti : son linge est encore ici."""
    rows = Ticket.objects.filter(
        ~Q(status__in=Ticket.OVER), reservation_ref=event.payload["reservation_id"]
    )
    for ticket in rows:
        notifications.notify_holders(
            HAND_OVER,
            ticket.establishment_id,
            "laundry.ticket_left",
            number=ticket.number,
            room=ticket.room,
        )
