"""Changer de table, déplacer des lignes, fusionner, changer de serveur (4.6, EF-POS-14)."""

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, notifications

from ..models import (
    Bill,
    Order,
    OrderLine,
    OrderMenu,
    Outlet,
    PreparationTicket,
    RecordStatus,
    Table,
)
from . import banquets, bills, orders

Status, Ticket = Order.Status, PreparationTicket.Status
# Le poste n'a plus rien à lire de ces envois.
DONE = [Ticket.SERVED, Ticket.CANCELLED]


def change_table(order_id, *, actor, expected_version, table_id) -> Order:
    """La commande entière passe à une table libre du même point de vente."""
    with transaction.atomic():
        outlet_id = Order.objects.values_list("outlet_id", flat=True).get(pk=order_id)
        # Même verrou que l'ouverture : deux commandes ne prennent pas la table ensemble.
        Outlet.objects.select_for_update().get(pk=outlet_id)
        order = orders.locked(order_id, actor, expected_version)
        if not order.table_id:
            raise Refused("Cette commande n'est pas à une table.", code="COMMANDE_SANS_TABLE")
        table = Table.objects.filter(
            pk=table_id, outlet_id=outlet_id, status=RecordStatus.ACTIVE
        ).first()
        if table is None:
            raise Refused("Table inconnue dans ce point de vente.", code="TABLE_INCONNUE")
        if table.pk == order.table_id:
            raise Refused("La commande est déjà à cette table.", code="TABLE_INCHANGEE")
        if table.orders.filter(status=Status.OPEN).exists():
            raise Refused(
                f"La table {table.number} est occupée : fusionnez les deux commandes, ou "
                "choisissez une table libre.",
                code="TABLE_OCCUPEE",
            )
        before = orders.place(order)
        order.tickets.exclude(status__in=DONE).update(moved_from=before)
        order.table = table
        audit.record(
            "order.change_table",
            order,
            before={"table": before},
            after={"table": orders.place(order)},
        )
        return orders.changed(order)


def _both(order_id, target_id, actor, expected_version):
    """Les deux commandes, verrouillées dans un ordre fixe : deux gestes croisés ne se bloquent
    pas."""
    if order_id == target_id:
        raise Refused("Choisissez une autre commande.", code="COMMANDE_INCHANGEE")
    list(Order.objects.select_for_update().filter(pk__in=[order_id, target_id]).order_by("pk"))
    source = orders.locked(order_id, actor, expected_version)
    target = orders.locked(target_id, actor)
    if (source.outlet_id, source.currency, source.prices_include_tax) != (
        target.outlet_id,
        target.currency,
        target.prices_include_tax,
    ):
        raise Refused(
            "Les deux commandes ne sont pas du même point de vente, ou pas aux mêmes prix.",
            code="COMMANDES_DIFFERENTES",
        )
    if (source.mode == Order.Mode.TAKEAWAY) != (target.mode == Order.Mode.TAKEAWAY):
        raise Refused(  # Leurs taxes peuvent différer (décision C5).
            "Une commande à emporter ne se mélange pas avec une autre.",
            code="COMMANDES_DIFFERENTES",
        )
    return source, target


def _carry(lines, source, target) -> None:
    """Passe des lignes à l'autre commande avec leur histoire. Seuls changent leur commande, leur
    envoi et leur convive, dont les numéros sont propres à chaque commande."""
    ids = [line.pk for line in lines]
    shift = target.covers or 0
    number = target.tickets.aggregate(n=Max("number"))["n"] or 0
    tickets = {}
    concerned = PreparationTicket.objects.filter(lines__in=ids).distinct()
    for ticket in concerned.order_by("number"):
        number += 1
        moved_from = "" if ticket.status in DONE else orders.place(source)
        if ticket.lines.exclude(pk__in=ids).exists():
            # Une partie reste : le poste voit deux envois, dans le même état.
            new = PreparationTicket.objects.create(
                order=target,
                number=number,
                moved_from=moved_from,
                **{
                    field: getattr(ticket, field)
                    for field in (
                        "establishment_id",
                        "station_id",
                        "status",
                        "sent_by_id",
                        "sent_at",
                        "started_at",
                        "ready_at",
                        "served_at",
                    )
                },
            )
        else:
            new = ticket
            ticket.order, ticket.number, ticket.moved_from = target, number, moved_from
            ticket.save(update_fields=["order", "number", "moved_from"])
        tickets[ticket.pk] = new
    OrderMenu.objects.filter(lines__in=ids).update(order=target)
    for line in lines:
        line.order = target
        if line.ticket_id:
            line.ticket = tickets[line.ticket_id]
        if line.guest:
            line.guest = line.guest + shift if target.covers else None
        line.save(update_fields=["order", "ticket", "guest"])
    # Un envoi dont il ne reste que des lignes annulées n'attend plus rien.
    for ticket in source.tickets.exclude(status__in=DONE):
        if not ticket.lines.exclude(status=OrderLine.Status.CANCELLED).exists():
            ticket.status = Ticket.CANCELLED
            ticket.save(update_fields=["status"])


def move_lines(order_id, *, actor, expected_version, target_id, line_ids) -> Order:
    """Une partie des lignes passe à une autre commande ouverte ; un menu se déplace entier."""
    with transaction.atomic():
        source, target = _both(order_id, target_id, actor, expected_version)
        wanted = {str(pk) for pk in line_ids}
        active = [
            line
            for line in source.lines.order_by("created_at", "id")
            if line.status != OrderLine.Status.CANCELLED
        ]
        menus = {line.menu_id for line in active if str(line.pk) in wanted and line.menu_id}
        chosen = [line for line in active if str(line.pk) in wanted or line.menu_id in menus]
        if not chosen or wanted - {str(line.pk) for line in active}:
            raise Refused("Ligne inconnue ou annulée.", code="LIGNE_INCONNUE")
        if len(chosen) == len(active):
            raise Refused(
                "Toutes les lignes partiraient : fusionnez les deux commandes.",
                code="TOUTES_LES_LIGNES",
            )
        settled = orders.settled_quantities(source)
        if any(line.pk in settled for line in chosen):
            raise Refused(
                "Une de ces lignes est déjà réglée, au moins en partie.", code="LIGNE_REGLEE"
            )
        # Les lignes annulées d'un menu suivent le reste du menu.
        chosen += source.lines.filter(menu__in=menus, status=OrderLine.Status.CANCELLED)
        _carry(chosen, source, target)
        audit.record(
            "order.move_lines",
            source,
            after={
                "to": target.number,
                "lines": [f"{line.active_quantity} × {line.name}" for line in chosen],
            },
        )
        orders.amended(target)
        if not source.lines.filter(status=OrderLine.Status.ENTERED).exists():
            bills.close_if_settled(source)
        return orders.amended(source)


def merge(order_id, *, actor, expected_version, target_id) -> Order:
    """La commande rejoint `target_id` : lignes et couverts s'y ajoutent, sa table se libère."""
    with transaction.atomic():
        source, target = _both(order_id, target_id, actor, expected_version)
        paid = Bill.objects.filter(order__in=[source, target], status=Bill.Status.SETTLED)
        if paid.exists():
            raise Refused(  # RG-CMD-04.
                "Une part de ces commandes est déjà réglée : elles ne se fusionnent plus.",
                code="COMMANDE_PARTIELLEMENT_REGLEE",
            )
        banquets.merged(source, target)
        _carry(list(source.lines.order_by("created_at", "id")), source, target)
        if target.covers and source.covers:
            target.covers += source.covers
        source.status, source.closed_at = Status.MERGED, timezone.now()
        source.merged_into = target
        audit.record(
            "order.merge",
            source,
            before={"place": orders.place(source), "covers": source.covers},
            after={"into": target.number, "place": orders.place(target), "covers": target.covers},
        )
        orders.amended(source)
        return orders.amended(target)


# Serveur responsable (RG-CMD-02).


def waiters(establishment_id) -> list[dict]:
    """Personnes qui prennent des commandes ici."""
    people = {m.user_id for m in notifications.holders("order.create", establishment_id)}
    found = [{"id": pk, "name": name} for pk, name in orders.names(people).items()]
    return sorted(found, key=lambda row: row["name"].lower())


def servers(order) -> list[dict]:
    """Les mêmes, sauf la responsable actuelle."""
    return [row for row in waiters(order.establishment_id) if row["id"] != order.server_id]


def entrust(order, server_id, actor) -> None:
    """Prévient la personne à qui un autre confie la commande."""
    if server_id != actor.user_id:
        member = Membership.objects.get(user_id=server_id)
        notifications.notify(
            member.pk, "order.received", number=order.number, place=orders.place(order)
        )


def change_server(order_id, *, actor, expected_version, server_id) -> Order:
    """Le nouveau devient responsable ; chaque ligne garde le nom de qui l'a saisie."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        if server_id not in {row["id"] for row in servers(order)}:
            raise Refused("Cette personne ne prend pas de commandes ici.", code="SERVEUR_INCONNU")
        before, order.server_id = order.server_id, server_id
        audit.record(
            "order.change_server",
            order,
            before={"server_id": str(before)},
            after={"server_id": str(server_id)},
        )
        entrust(order, server_id, actor)
        return orders.changed(order)
