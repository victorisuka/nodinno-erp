"""Fin de service : commandes encore rattachées à une caisse, et leur transfert (8.3)."""

from django.db import transaction

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.services import audit
from apps.socle.models import CashSession

from ..models import Order, OutletRegister
from . import orders


def attached(session):
    """Commandes ouvertes que cette caisse doit encore encaisser ou passer."""
    return orders.orders().filter(session=session, status=Order.Status.OPEN).order_by("opened_at")


def check_closing(session) -> None:
    """RG-SRV-02 : la caisse ne se ferme pas tant qu'une commande ouverte lui est rattachée."""
    count = attached(session).count()
    if count:
        many = "s" if count > 1 else ""
        raise Refused(
            f"{count} commande{many} encore ouverte{many} sur cette caisse. Encaissez, ou passez "
            "à une autre caisse ouverte.",
            code="COMMANDES_OUVERTES",
        )


def _allowed(session, actor) -> None:
    if session.opened_by_id != actor.user_id and not actor.sees_all:
        raise PermissionRefused("Cette caisse est tenue par une autre personne.")


def pending(session, actor) -> dict:
    """Ce qui empêche la clôture, et les caisses ouvertes qui peuvent le reprendre."""
    _allowed(session, actor)
    rows = list(attached(session))
    links = OutletRegister.objects.filter(outlet_id__in={row.outlet_id for row in rows})
    targets = (
        CashSession.objects.filter(
            status=CashSession.Status.OPEN, register_id__in=links.values("register_id")
        )
        .exclude(pk=session.pk)
        .select_related("register")
        .order_by("register__name")
    )
    return {"orders": rows, "targets": list(targets)}


def _move(order, session_id) -> None:
    target = CashSession.objects.select_related("register").filter(pk=session_id).first()
    served = order.outlet.register_links.values_list("register_id", flat=True)
    if target is None or target.register_id not in served:
        raise Refused(f"Cette caisse ne sert pas {order.outlet.name}.", code="CAISSE_INCONNUE")
    if target.pk == order.session_id:
        raise Refused("La commande est déjà sur cette caisse.", code="CAISSE_INCHANGEE")
    orders.held_open(target)
    before, order.session_id = order.session_id, target.pk
    # La note déjà demandée reste valable : le total ne change pas (RG-CMD-05).
    orders.changed(order)
    audit.record(
        "order.transfer",
        order,
        before={"session": str(before)},
        after={"session": str(target.pk), "register": target.register.name},
    )


def transfer(order_id, *, actor, expected_version, session_id) -> Order:
    """Une commande passe à une autre caisse ouverte du point de vente."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        _move(order, session_id)
    return orders.orders().get(pk=order_id)


def transfer_all(session, *, actor, session_id) -> int:
    """Toutes les commandes ouvertes de la caisse, d'un geste, ou aucune."""
    _allowed(session, actor)
    with transaction.atomic():
        rows = Order.objects.select_for_update().filter(session=session, status=Order.Status.OPEN)
        found = list(rows.order_by("pk"))
        for order in found:
            _move(order, session_id)
    return len(found)
