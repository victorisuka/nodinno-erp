"""Envoi aux postes, écran de préparation et annulation après l'envoi (4.5, 5 et 10.2)."""

import datetime

from django.db import transaction
from django.db.models import Max, Prefetch, Q
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.services import audit, domain_events, events
from apps.core.services.legal_entities import VersionConflict

from ..models import Cancellation, Order, OrderLine, OrderOperation, PreparationTicket
from . import bills, clock, menu, orders

Line, Ticket = OrderLine.Status, PreparationTicket.Status
# Un envoi prêt quitte l'écran du poste après ce délai, même si personne ne le marque servi.
READY_SHOWN = datetime.timedelta(minutes=15)


class ApprovalRequired(PermissionRefused):
    default_code = "ACCORD_REQUIS"
    default_detail = "L'accord d'un responsable est nécessaire pour annuler une ligne envoyée."


# Envoi (5.1).


def _station(item):
    """Poste de l'article, sinon celui de sa famille ; aucun s'il ne se prépare pas."""
    return (item.station or item.category.station) if item.prepared else None


def send(order_id, *, actor, operation_id, expected_version, courses=None) -> Order:
    """`courses` : seulement ces étapes ; le reste attend d'être réclamé."""
    with transaction.atomic():
        order = orders.locked(order_id, actor)
        known = OrderOperation.objects.filter(operation_id=operation_id).first()
        if known:
            if known.order_id != order.pk:
                raise Refused("Envoi déjà reçu pour une autre commande.", code="DOUBLON")
            return orders.orders().get(pk=order.pk)
        if order.version != expected_version:
            raise VersionConflict
        if bills.pays_first(order):
            raise Refused(
                "Ici, la commande part en préparation une fois payée.", code="A_PAYER_AVANT"
            )
        lines = order.lines.filter(status=Line.ENTERED)
        if courses is not None:
            lines = lines.filter(course__in=courses)
        if not _dispatch(order, lines, actor):
            raise Refused("Rien de nouveau à envoyer.", code="RIEN_A_ENVOYER")
        OrderOperation.objects.create(order=order, operation_id=operation_id)
        return orders.changed(order)


def send_paid(order, actor) -> None:
    """Comptoir qui fait payer avant : tout part, dans la transaction du paiement (6.4)."""
    _dispatch(order, order.lines.filter(status=Line.ENTERED), actor)


def _dispatch(order, lines, actor) -> bool:
    """Un envoi par poste ; faux s'il n'y a rien à envoyer."""
    lines = list(
        lines.select_related("item__station", "item__category__station").order_by(
            "created_at", "id"
        )
    )
    wanted, stations = {}, {}
    for line in lines:
        wanted[line.item_id] = wanted.get(line.item_id, 0) + line.active_quantity
        stations.setdefault(_station(line.item), []).append(line)
    menu.take(wanted)
    now = clock.now()
    direct = stations.pop(None, [])
    _mark(direct, status=Line.SERVED, sent_at=now)  # RG-PRE-02.
    number = order.tickets.aggregate(n=Max("number"))["n"] or 0
    for station in sorted(stations, key=lambda s: s.name):
        number += 1
        ticket = PreparationTicket.objects.create(
            establishment_id=order.establishment_id,
            order=order,
            station=station,
            number=number,
            sent_by_id=actor.user_id,
            sent_at=now,
            offline=clock.offline(),
        )
        _mark(stations[station], status=Line.SENT, sent_at=now, ticket=ticket)
    return bool(lines)


def _mark(lines, **values) -> None:
    OrderLine.objects.filter(pk__in=[line.pk for line in lines]).update(**values)


# Écran de préparation (5.2). Aucun prix n'en sort (RG-PRE-05).


def board(establishment_id, station_id=None):
    """À préparer, prêts depuis peu, et annulations que le poste n'a pas encore lues."""
    unread = Cancellation.objects.filter(seen_at=None, line__ticket__isnull=False)
    shown = (
        Q(status__in=[Ticket.SENT, Ticket.STARTED])
        | Q(status=Ticket.READY, ready_at__gt=timezone.now() - READY_SHOWN)
        | Q(pk__in=unread.values("line__ticket"))
    )
    rows = PreparationTicket.objects.filter(shown, establishment_id=establishment_id)
    if station_id:
        rows = rows.filter(station_id=station_id)
    lines = OrderLine.objects.order_by("created_at", "id").prefetch_related(
        "options", Prefetch("cancellations", queryset=unread, to_attr="unread")
    )
    return (
        rows.select_related("station", "order__outlet", "order__table")
        .prefetch_related(Prefetch("lines", queryset=lines))
        .order_by("sent_at", "number")
    )


def _ticket(ticket_id) -> PreparationTicket:
    """La commande d'abord, comme partout : la salle et la cuisine ne se bloquent pas.

    Sa version ne bouge pas : un plat prêt ne fait pas refuser la saisie en cours en salle.
    """
    order_id = PreparationTicket.objects.values_list("order_id", flat=True).get(pk=ticket_id)
    order = Order.objects.select_for_update().get(pk=order_id)
    ticket = PreparationTicket.objects.select_for_update().get(pk=ticket_id)
    ticket.order = order
    return ticket


def _move(ticket, status, lines, **stamps) -> PreparationTicket:
    for field, value in {"status": status, **stamps}.items():
        setattr(ticket, field, value)
    ticket.save()
    ticket.lines.exclude(status=Line.CANCELLED).update(status=lines)
    events.emit("order.changed")
    return ticket


def _refuse_closed(ticket) -> None:
    if ticket.status == Ticket.CANCELLED:
        raise Refused("Cet envoi est annulé.", code="ENVOI_ANNULE")
    if ticket.status == Ticket.SERVED:
        raise Refused("Cet envoi est déjà servi.", code="ENVOI_SERVI")


def start(ticket_id) -> PreparationTicket:
    """« Commencé ». Sur un envoi prêt, c'est aussi le retour après un geste de trop."""
    with transaction.atomic():
        ticket = _ticket(ticket_id)
        _refuse_closed(ticket)
        if ticket.status == Ticket.STARTED:
            return ticket
        started = ticket.started_at or timezone.now()
        return _move(ticket, Ticket.STARTED, Line.SENT, started_at=started, ready_at=None)


def ready(ticket_id) -> PreparationTicket:
    with transaction.atomic():
        ticket = _ticket(ticket_id)
        _refuse_closed(ticket)
        if ticket.status == Ticket.READY:
            return ticket
        return _move(ticket, Ticket.READY, Line.READY, ready_at=timezone.now())


def serve(ticket_id, *, actor) -> Order:
    """En salle : les plats sont sur la table."""
    with transaction.atomic():
        ticket = _ticket(ticket_id)
        order = orders.get(ticket.order_id, actor)
        if ticket.status != Ticket.SERVED:
            _refuse_closed(ticket)
            _move(ticket, Ticket.SERVED, Line.SERVED, served_at=timezone.now())
        return order


def hand_over(order_id, *, actor) -> Order:
    """À emporter ou en chambre : tout est remis au client d'un seul geste."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        orders._allow(order, actor)
        rows = order.tickets.exclude(status__in=[Ticket.SERVED, Ticket.CANCELLED])
        if order.lines.filter(status=Line.ENTERED).exists() or not rows:
            raise Refused("Rien n'est prêt à remettre.", code="RIEN_A_REMETTRE")
        if rows.exclude(status=Ticket.READY).exists():
            raise Refused("Une partie est encore en préparation.", code="PREPARATION_EN_COURS")
        for ticket in rows:
            _move(ticket, Ticket.SERVED, Line.SERVED, served_at=timezone.now())
        return orders.get(order_id, actor)


def serve_offline(order) -> None:
    """Commande sur place payée hors ligne : les plats annoncés de vive voix sont mangés (9.1)."""
    rows = order.tickets.filter(offline=True)
    for ticket in rows.exclude(status__in=[Ticket.SERVED, Ticket.CANCELLED]):
        _move(ticket, Ticket.SERVED, Line.SERVED, served_at=clock.now())


def acknowledge(ticket_id, cancellation_ids, moved_from="") -> None:
    """Seulement ce que l'écran montrait : un autre avis a pu arriver entre-temps."""
    if moved_from:
        shown = PreparationTicket.objects.filter(pk=ticket_id, moved_from=moved_from)
        if shown.update(moved_from=""):
            events.emit("order.changed")
    rows = Cancellation.objects.filter(
        line__ticket_id=ticket_id, pk__in=cancellation_ids, seen_at=None
    )
    if rows.update(seen_at=timezone.now()):
        events.emit("order.changed")


# Annulation après l'envoi (4.5 et 10.2).


def _authorise(actor, approver_id) -> None:
    if not actor.may_cancel and approver_id is None:
        raise ApprovalRequired


def _started_menu(line) -> bool:
    """L'entrée est partie : renoncer au dessert baisse le prix du menu, avec motif et accord."""
    if not line.menu_id:
        return False
    return line.menu.lines.exclude(sent_at=None).exists()


def cancel_line(
    line_id, *, actor, expected_version, reason, quantity=None, prepared=False, approver_id=None
) -> Order:
    """La ligne reste telle qu'elle a été envoyée ; l'annulation s'écrit à côté (V3)."""
    order_id = OrderLine.objects.values_list("order_id", flat=True).get(pk=line_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        line = order.lines.select_related("ticket").get(pk=line_id)
        if line.status == Line.ENTERED:
            if not _started_menu(line):
                raise Refused(
                    "Cette ligne n'est pas envoyée : retirez-la.", code="LIGNE_NON_ENVOYEE"
                )
            quantity = None  # Une ligne en attente s'annule entière.
        if not line.active_quantity:
            raise Refused("Cette ligne est déjà annulée.", code="LIGNE_ANNULEE")
        _authorise(actor, approver_id)
        reason = reason.strip()
        if not reason:
            raise Refused("Indiquez le motif de l'annulation.", code="MOTIF_OBLIGATOIRE")
        quantity = quantity or line.active_quantity
        if quantity > line.active_quantity:
            raise Refused(
                f"Il ne reste que {line.active_quantity} à annuler.", code="QUANTITE_INVALIDE"
            )
        settled = orders.settled_quantities(order).get(line.pk, 0)
        if quantity > line.active_quantity - settled:
            raise Refused(
                "Cette ligne est déjà réglée, au moins en partie : passez par un remboursement.",
                code="LIGNE_REGLEE",
            )
        orders.refuse_free(order, line, quantity)
        _cancel(order, line, quantity, reason, prepared, actor, approver_id)
        if not order.lines.exclude(status=Line.CANCELLED).exists():
            orders.close_cancelled(order, reason)  # Section 2 : tout est annulé.
        else:
            bills.close_if_settled(order)  # Le reste annulé, tout est payé.
        return orders.amended(order)


def cancel_sent(order, *, actor, reason, prepared, approver_id) -> None:
    """Annule tout ce qui est parti ; appelé par l'annulation de la commande, sous son verrou."""
    lines = order.lines.exclude(status__in=[Line.ENTERED, Line.CANCELLED])
    lines = list(lines.select_related("ticket").order_by("item_id", "id"))
    if lines:
        _authorise(actor, approver_id)
    for line in lines:
        _cancel(order, line, line.active_quantity, reason, prepared, actor, approver_id)


def _cancel(order, line, quantity, reason, prepared, actor, approver_id) -> None:
    ticket = line.ticket
    # Sorti du poste, c'est une perte, quoi que dise l'écran. Sans poste, rien ne le prouve.
    prepared = prepared or bool(ticket and line.status in (Line.READY, Line.SERVED))
    before = line.active_quantity
    line.cancelled_quantity += quantity
    if not line.active_quantity:
        line.status = Line.CANCELLED
    line.save(update_fields=["cancelled_quantity", "status"])
    # Le poste n'a rien à lire d'un envoi déjà servi, ou qu'il n'a jamais reçu.
    unseen = ticket is not None and ticket.status != Ticket.SERVED
    Cancellation.objects.create(
        line=line,
        quantity=quantity,
        reason=reason,
        prepared=prepared,
        requested_by_id=actor.user_id,
        approved_by_id=None if actor.may_cancel else approver_id,
        seen_at=None if unseen else timezone.now(),
        session_id=order.session_id,
    )
    if ticket and not ticket.lines.exclude(status=Line.CANCELLED).exists():
        PreparationTicket.objects.filter(pk=ticket.pk).update(status=Ticket.CANCELLED)
    if not prepared and line.sent_at:
        menu.give_back(line.item_id, quantity)
    approved_by = None if actor.may_cancel else approver_id
    audit.record(
        "order_line.cancel",
        order,
        before={"item": line.name, "quantity": before},
        after={
            "quantity": line.active_quantity,
            "reason": reason,
            "prepared": prepared,
            "approved_by": str(approved_by) if approved_by else None,
        },
    )
    domain_events.publish(
        "order_line.cancelled",
        {
            "order_id": str(order.pk),
            "line_id": str(line.pk),
            "menu_item_id": str(line.item_id),
            "quantity": quantity,
            "prepared": prepared,
            "establishment_id": str(order.establishment_id),
        },
        producer="pos",
    )
