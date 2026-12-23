"""Vente d'un menu composé (EF-POS-04) : une ligne par étape, chacune vers son poste."""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from apps.core.errors_identity import Refused
from apps.socle.services import money

from ..models import Order, OrderLine, OrderMenu, OrderOperation
from . import menu, orders
from .clock import local_now

ZERO = Decimal(0)


def shares(price, weights, currency) -> list[Decimal]:
    """Répartit le prix au prorata des prix seuls ; la somme est exacte (RG-CAR-05).

    L'arrondi se cumule : aucune part n'est négative et l'écart final va au dernier article.
    """
    weights = [Decimal(w) for w in weights]
    if not sum(weights):
        weights = [Decimal(1)] * len(weights)
    whole, reached, given, result = sum(weights), ZERO, ZERO, []
    for weight in weights:
        reached += weight
        until = price if reached == whole else money.quantize(price * reached / whole, currency)
        result.append(until - given)
        given = until
    return result


def _picked(item, choices) -> list[tuple]:
    """(étape, article proposé, saisie) pour chaque étape du menu, dans l'ordre."""
    wanted = {str(row["step_id"]): row for row in choices}
    steps = list(item.steps.all())
    if set(wanted) - {str(step.pk) for step in steps}:
        raise Refused(f"{item.name} a changé : composez-le de nouveau.", code="MENU_MODIFIE")
    result = []
    for step in steps:
        row = wanted.get(str(step.pk))
        if row is None:
            raise Refused(f"{item.name} : choisissez {step.name.lower()}.", code="ETAPE_MANQUANTE")
        choice = next(
            (c for c in step.choices.all() if str(c.item_id) == str(row["item_id"])), None
        )
        if choice is None:
            raise Refused(f"Article non proposé pour {step.name.lower()}.", code="ARTICLE_INCONNU")
        result.append((step, choice, row))
    return result


def _kept(order, choices) -> list[tuple]:
    """(étape, supplément, plat, saisie) d'un menu vendu hors ligne, tel que le terminal l'a vu."""
    found = {str(d.pk): d for d in menu.items().filter(establishment_id=order.establishment_id)}
    result = []
    for row in choices:
        dish = found.get(str(row["item_id"]))
        if dish is None:
            raise Refused("Article inconnu.", code="ARTICLE_INCONNU")
        supplement = orders.kept_price(row["supplement"], order.currency)
        result.append((row["course"], supplement, dish, row))
    return result


def _check_dish(dish, order, state, quantity) -> None:
    """Le menu décide où et quand ses plats se servent : seul compte ce qui reste à servir."""
    found = [b for b in state.blockers(dish) if b in ("archive", "epuise")]
    if found:
        raise Refused(f"{dish.name} {orders.REASONS[found[0]]}.", code="ARTICLE_EPUISE")
    _, left = state.availability(dish)
    if left is None:
        return
    entered = order.lines.filter(item=dish, status=OrderLine.Status.ENTERED)
    if quantity + (entered.aggregate(n=Sum("quantity"))["n"] or 0) > left:
        raise Refused(f"Il ne reste que {left} {dish.name}.", code="ARTICLE_EPUISE")


def add(
    order_id, *, actor, operation_id, item_id, choices, quantity=1, guest=None, kept=None
) -> Order:
    """`choices` : [{"step_id", "item_id", "option_ids", "note", "allergy"}], un par étape.

    `kept` : vendu hors ligne, le prix du menu sur le terminal. Chaque choix porte alors aussi
    `course`, `supplement` et `options` ({id: prix}) : la composition a pu changer depuis (9.3).
    """
    with transaction.atomic():
        order = orders.locked(order_id, actor)
        if orders.already_received(order, operation_id):
            return orders.orders().get(pk=order.pk)
        rows = menu.with_steps(menu.items())
        item = rows.filter(
            pk=item_id, establishment_id=order.establishment_id, is_menu=True
        ).first()
        if item is None:
            raise Refused("Menu inconnu.", code="ARTICLE_INCONNU")
        orders._guest(order, guest)
        orders._quantity(quantity)
        if kept is None:
            orders._check_sale(item, order.outlet, quantity)
            picked = [
                (step.course, choice.supplement, menu.items().get(pk=choice.item_id), row)
                for step, choice, row in _picked(item, choices)
            ]
            price = menu.price_at(item, order.outlet_id, local_now(order.establishment_id))
        else:
            picked = _kept(order, choices)
            price = orders.kept_price(kept, order.currency)
        state = menu.SaleState(order.establishment_id, order.outlet_id)
        parts = shares(price, [dish.price or 0 for _, _, dish, _ in picked], order.currency)
        sold = OrderMenu.objects.create(
            order=order,
            item=item,
            name=item.name,
            price=price,
            quantity=quantity,
            created_by_id=actor.user_id,
        )
        for (course, supplement, dish, row), part in zip(picked, parts, strict=True):
            if kept is None:
                _check_dish(dish, order, state, quantity)
                chosen = orders._chosen(dish, row.get("option_ids") or ())
            else:
                chosen = orders.kept_options(dish, row["options"])
            family = orders.sales_family(order, dish)
            line = OrderLine.objects.create(
                order=order,
                menu=sold,
                item=dish,
                name=dish.name,
                short_name=dish.short_name,
                unit_price=part + supplement,
                sales_family=family,
                taxes=orders._taxes(order, family),
                quantity=quantity,
                guest=guest,
                course=course,
                note=(row.get("note") or "").strip(),
                allergy=(row.get("allergy") or "").strip(),
                created_by_id=actor.user_id,
            )
            orders._set_options(line, chosen)
        OrderOperation.objects.create(order=order, operation_id=operation_id)
        return orders.amended(order)


def remove(menu_id, *, actor, expected_version) -> Order:
    """Avant tout envoi, le menu entier disparaît ; ensuite, ses plats s'annulent un à un."""
    order_id = OrderMenu.objects.values_list("order_id", flat=True).get(pk=menu_id)
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        sold = OrderMenu.objects.filter(pk=menu_id, order=order).first()
        if sold is None:
            raise orders.VersionConflict
        lines = list(sold.lines.exclude(status=OrderLine.Status.CANCELLED))
        if any(line.status != OrderLine.Status.ENTERED for line in lines):
            raise Refused(
                "Ce menu est commencé : annulez les plats un à un.", code="LIGNE_DEJA_ENVOYEE"
            )
        settled = orders.settled_quantities(order)
        for line in lines:
            if line.pk in settled:
                raise Refused("Cette ligne est déjà réglée.", code="LIGNE_REGLEE")
            orders.refuse_free(order, line, line.quantity)
            if orders.active_discount(line):
                raise Refused("Retirez d'abord la remise de ce menu.", code="LIGNE_REMISEE")
            orders.drop(line)
        if not sold.lines.exists():
            sold.delete()
        return orders.amended(order)
