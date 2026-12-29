"""Commandes (4.3 à 4.5) : ouverture, saisie des lignes, annulation, lecture."""

import datetime
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, F, Max, OuterRef, Q, Sum
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.models import Establishment, User
from apps.core.services import audit, domain_events, events, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import CashSession
from apps.socle.services import money, taxes

from ..models import (
    Bill,
    BillLine,
    Inclusion,
    LineDiscount,
    Option,
    OptionGroup,
    Order,
    OrderLine,
    OrderLineOption,
    OrderOperation,
    Outlet,
    PreparationTicket,
    RecordStatus,
    Table,
    TableReservation,
)
from . import menu
from .clock import local_now, now, offline, today, upcoming, zone

logger = logging.getLogger(__name__)
Status, Mode = Order.Status, Order.Mode
ZERO = Decimal(0)
MAX_QUANTITY = 999
POPULAR_DAYS = 30
POPULAR_COUNT = 12
REASONS = {
    "archive": "n'est plus à la carte",
    "sans_prix": "n'a pas de prix",
    "epuise": "est épuisé",
    "hors_horaire": "ne se vend pas à cette heure",
}


@dataclass(frozen=True)
class Actor:
    """Personne qui agit, et ce qu'elle peut de plus qu'un serveur (RG-CMD-07)."""

    user_id: object
    sees_all: bool = False
    may_price: bool = False
    may_cancel: bool = False  # Une ligne envoyée, sans l'accord d'un autre.
    may_refund: bool = False  # Un responsable : rembourser, laisser partir sans payer (6.6).
    # Remise accordée seul, en pourcentage ; None : sans plafond (6.3).
    discount_cap: Decimal | None = ZERO
    may_offer: bool = False


def orders():
    return Order.objects.select_related("outlet", "table", "session__register", "merged_into")


def names(user_ids) -> dict:
    """Lus à part : une personne hors de l'organisation (assistance) y est invisible, et une
    jointure ferait disparaître sa commande avec elle."""
    users = User.objects.filter(pk__in=set(user_ids))
    return {user.pk: f"{user.first_name} {user.last_name}".strip() for user in users}


def visible(order, actor) -> bool:
    return actor.sees_all or order.server_id == actor.user_id


def _allow(order, actor) -> None:
    if not visible(order, actor):
        raise PermissionRefused("Cette commande est suivie par une autre personne.")


def get(order_id, actor) -> Order:
    order = orders().get(pk=order_id)
    _allow(order, actor)
    return order


def locked(order_id, actor, expected_version=None) -> Order:
    """Commande ouverte, à la version lue par l'écran (RG-CMD-06)."""
    order = Order.objects.select_for_update().get(pk=order_id)
    _allow(order, actor)
    if order.status != Status.OPEN:
        raise Refused("Cette commande n'est plus ouverte.", code="COMMANDE_FERMEE")
    if expected_version is not None and order.version != expected_version:
        raise VersionConflict
    return order


def changed(order) -> Order:
    order.version += 1
    order.save()
    events.emit("order.changed")
    return orders().get(pk=order.pk)


def amended(order) -> Order:
    """Ce qui est à payer a changé : la note déjà demandée ne vaut plus rien (6.1)."""
    void_bills(order)
    return changed(order)


def void_bills(order) -> None:
    """Les parts à payer s'annulent ; les points qu'elles réservaient se libèrent."""
    from . import loyalty

    rows = order.bills.filter(status=Bill.Status.OPEN)
    refs = list(rows.exclude(loyalty_ref="").values_list("loyalty_ref", flat=True))
    rows.update(status=Bill.Status.CANCELLED)
    loyalty.dropped(refs)


def settled_quantities(order) -> dict:
    """Quantité de chaque ligne déjà réglée : elle ne se corrige ni ne s'annule plus (RG-ADD-01)."""
    rows = BillLine.objects.filter(bill__order=order, bill__status=Bill.Status.SETTLED)
    return dict(rows.values_list("line_id").annotate(n=Sum("quantity")))


def included_quantities(order) -> dict:
    """Quantité de chaque ligne comprise dans un séjour : elle ne se paie pas (7.5)."""
    rows = Inclusion.objects.filter(line__order=order, withdrawn_at=None)
    return dict(rows.values_list("line_id").annotate(n=Sum("quantity")))


def active_discount(line) -> LineDiscount | None:
    """Remise ou offert en vigueur sur la ligne ; une seule à la fois."""
    return next((row for row in line.discounts.all() if row.withdrawn_at is None), None)


def offered_quantity(discount) -> int:
    return discount.quantity if discount and discount.kind == LineDiscount.Kind.OFFERED else 0


def reduction(discount, payable, currency) -> Decimal:
    """Remise en vigueur, dans la base du prix. Annuler une unité en retire sa part."""
    if discount is None or discount.kind != LineDiscount.Kind.DISCOUNT:
        return ZERO
    return money.quantize(discount.amount * payable / discount.quantity, currency)


def refuse_free(order, line, quantity) -> None:
    """Retirer d'abord la mention « compris » rend son repas au client ; de même pour un offert."""
    included = included_quantities(order).get(line.pk, 0)
    offered = offered_quantity(active_discount(line))
    settled = settled_quantities(order).get(line.pk, 0)
    if quantity <= line.active_quantity - included - offered - settled:
        return
    if included:
        raise Refused(
            "Cette ligne est comprise dans un séjour : retirez d'abord cette mention.",
            code="LIGNE_COMPRISE",
        )
    if offered:
        raise Refused("Cette ligne est offerte : retirez d'abord l'offert.", code="LIGNE_OFFERTE")


# Caisse du point de vente (RG-CMD-01, décision C8).


def sessions(outlet):
    """Sessions ouvertes sur les caisses rattachées au lieu."""
    return (
        CashSession.objects.filter(
            status=CashSession.Status.OPEN,
            register_id__in=outlet.register_links.values("register_id"),
        )
        .select_related("register")
        .order_by("register__name")
    )


def chosen_session(outlet, user_id, session_id):
    """Celle choisie, sinon celle du serveur, sinon la seule ouverte."""
    found = list(sessions(outlet))
    if not found:
        raise Refused(
            f"Aucune caisse n'est ouverte pour {outlet.name}.", code="AUCUNE_CAISSE_OUVERTE"
        )
    if session_id:
        chosen = [s for s in found if str(s.pk) == str(session_id)]
        if not chosen:
            raise Refused("Cette caisse n'est pas ouverte ici.", code="CAISSE_INCONNUE")
        return chosen[0]
    own = [s for s in found if s.opened_by_id == user_id]
    if own:
        return own[0]
    if len(found) > 1:
        raise Refused(
            "Plusieurs caisses sont ouvertes : choisissez-en une.", code="CAISSE_A_CHOISIR"
        )
    return found[0]


# Ouverture (4.3).


def held_open(session) -> CashSession:
    """Verrou contre une clôture au même moment : la caisse fermée ne reçoit plus rien."""
    session = CashSession.objects.select_for_update().get(pk=session.pk)
    if session.status != CashSession.Status.OPEN:
        raise Refused("Cette caisse vient d'être fermée.", code="CAISSE_FERMEE")
    return session


def _table(outlet, table_id, share) -> Table:
    table = Table.objects.filter(pk=table_id, outlet=outlet).first()
    if table is None or (table.status != RecordStatus.ACTIVE and not offline()):
        raise Refused("Table inconnue dans ce point de vente.", code="TABLE_INCONNUE")
    if not share and table.orders.filter(status=Status.OPEN).exists():
        raise Refused(
            f"Une commande est déjà ouverte sur la table {table.number}.", code="TABLE_OCCUPEE"
        )
    return table


def open_order(
    *,
    establishment_id,
    outlet_id,
    actor,
    key,
    table_id=None,
    covers=None,
    session_id=None,
    share=False,
    mode=None,
    contact_name="",
    contact_phone="",
    room="",
    due_time=None,
) -> Order:
    """`share` : un second groupe s'installe à une table déjà occupée. `due_time` : heure du lieu
    (« 19:30 ») où la commande à emporter ou en chambre est attendue."""
    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    with transaction.atomic():
        # Le verrou du lieu protège à la fois la table, le numéro du jour et le double envoi.
        outlet = (
            Outlet.objects.select_for_update()
            .filter(pk=outlet_id, establishment_id=establishment_id)
            .first()
        )
        if outlet is None:
            raise Refused("Point de vente inconnu.", code="POINT_DE_VENTE_INCONNU")
        existing = orders().filter(idempotency_key=key).first()
        if existing:
            _allow(existing, actor)
            return existing
        if outlet.status != RecordStatus.ACTIVE and not offline():
            raise Refused("Ce point de vente est archivé.", code="POINT_DE_VENTE_ARCHIVE")
        session = held_open(chosen_session(outlet, actor.user_id, session_id))
        table = _table(outlet, table_id, share) if table_id else None
        if table and not covers:
            raise Refused("Indiquez le nombre de couverts.", code="COUVERTS_OBLIGATOIRES")
        mode = mode or (Mode.TABLE if table else Mode.COUNTER)
        if (mode == Mode.TABLE) != bool(table):
            raise Refused("Une commande sur place a une table.", code="TABLE_INCONNUE")
        contact = _contact(
            outlet, mode, name=contact_name, phone=contact_phone, room=room, due_time=due_time
        )
        day = today(establishment_id)
        last = Order.objects.filter(outlet=outlet, business_date=day).aggregate(n=Max("number"))
        order = Order.objects.create(
            establishment_id=establishment_id,
            outlet=outlet,
            table=table,
            session=session,
            server_id=actor.user_id,
            business_date=day,
            number=(last["n"] or 0) + 1,
            mode=mode,
            covers=covers,
            **contact,
            currency=Establishment.objects.get(pk=establishment_id).main_currency,
            prices_include_tax=parameters.get("pos.prices_include_tax", establishment_id),
            opened_at=now(),
            idempotency_key=key,
        )
        audit.record(
            "order.open",
            order,
            after={
                "number": order.number,
                "outlet": outlet.code,
                "table": table.number if table else None,
                "covers": covers,
                "mode": mode,
            },
        )
        if mode == Mode.ROOM and outlet.tray_item_id:
            _add_tray(order, actor)
        domain_events.publish(
            "order.opened",
            {"order_id": str(order.pk), "establishment_id": str(establishment_id)},
            producer="pos",
        )
        events.emit("order.changed")
    return orders().get(pk=order.pk)


# À emporter et en chambre (4.7).


def serves_rooms(outlet) -> bool:
    """Un lieu de service en chambre, ou un restaurant relié à un hôtel."""
    from . import rooms

    return outlet.kind == Outlet.Kind.ROOM_SERVICE or rooms.hotel(outlet.establishment_id)


def _contact(outlet, mode, *, name, phone, room, due_time) -> dict:
    """Ce que le mode exige : un nom et une heure, ou une chambre et une heure."""
    from . import rooms

    name, phone, room = (name or "").strip(), (phone or "").strip(), (room or "").strip()
    if mode not in (Mode.TAKEAWAY, Mode.ROOM):
        if name or phone or room or due_time:
            raise Refused(
                "Le nom, la chambre et l'heure vont avec une commande à emporter ou en chambre.",
                code="MODE_INVALIDE",
            )
        return {}
    if not due_time:
        raise Refused("Indiquez l'heure souhaitée.", code="HEURE_OBLIGATOIRE")
    if mode == Mode.TAKEAWAY:
        if not name:
            raise Refused("Indiquez le nom du client.", code="NOM_OBLIGATOIRE")
        room = ""
    else:
        if not serves_rooms(outlet):
            raise Refused(
                "Aucun hôtel n'est relié à ce point de vente.", code="SERVICE_EN_CHAMBRE_ABSENT"
            )
        if not room:
            raise Refused("Indiquez le numéro de chambre.", code="CHAMBRE_OBLIGATOIRE")
        room = rooms.known_room(outlet.establishment_id, room)
    return {
        "contact_name": name,
        "contact_phone": phone,
        "room": room,
        "due_at": upcoming(outlet.establishment_id, due_time),
    }


def _add_tray(order, actor) -> None:
    """Épuisé, archivé ou hors horaire, le supplément ne bloque pas la commande."""
    try:
        with transaction.atomic():
            add_line(
                order.pk, actor=actor, operation_id=uuid.uuid4(), item_id=order.outlet.tray_item_id
            )
    except Refused:
        logger.warning("Supplément de plateau non ajouté à la commande %s", order.pk)


CONTACT = {"contact_name": "name", "contact_phone": "phone", "room": "room"}


def update(order_id, *, actor, expected_version, covers=None, due_time=None, **contact) -> Order:
    """Couverts, ou coordonnées et heure d'une commande à emporter ou en chambre."""
    unknown = set(contact) - set(CONTACT)
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        order = locked(order_id, actor, expected_version)
        if covers is not None:
            order.covers = covers
        if contact or due_time:
            given = {CONTACT[field]: getattr(order, field) for field in CONTACT}
            given |= {CONTACT[field]: value for field, value in contact.items()}
            kept = local_time(order)
            values = _contact(order.outlet, order.mode, due_time=due_time or kept, **given)
            if (due_time or kept) == kept:
                values.pop("due_at", None)  # La même heure reste celle du même jour.
            for field, value in values.items():
                setattr(order, field, value)
        return changed(order)


def local_time(order) -> str | None:
    """Heure attendue, à l'horloge du lieu."""
    if not order.due_at:
        return None
    return f"{order.due_at.astimezone(zone(order.establishment_id)):%H:%M}"


def place(order) -> str:
    """« Table 4 », « Chambre 102 » : la commande telle qu'on la nomme en salle."""
    if order.table_id:
        return f"Table {order.table.number}"
    if order.mode == Mode.ROOM:
        return f"Chambre {order.room}"
    if order.mode == Mode.TAKEAWAY:
        return f"À emporter {order.number}"
    return f"Commande {order.number}"


# Lignes (4.4).


def _check_sale(item, outlet, quantity) -> None:
    links = {link.outlet_id for link in item.outlet_links.all()}
    if links and outlet.pk not in links:
        raise Refused(f"{item.name} ne se vend pas ici.", code="ARTICLE_INDISPONIBLE")
    state = menu.SaleState(item.establishment_id)
    found = state.blockers(item)
    if found:
        code = "ARTICLE_EPUISE" if "epuise" in found else "ARTICLE_INDISPONIBLE"
        raise Refused(f"{item.name} {REASONS[found[0]]}.", code=code)
    _, left = state.availability(item)
    if left is not None and quantity > left:
        raise Refused(f"Il ne reste que {left} {item.name}.", code="ARTICLE_EPUISE")


def kept_options(item, prices) -> list[Option]:
    """Choix d'une saisie hors ligne, au prix du terminal, même retirés de la carte depuis (9.3)."""
    prices = {str(pk): Decimal(price) for pk, price in prices.items()}
    rows = Option.objects.select_related("group").filter(
        pk__in=prices, group__establishment_id=item.establishment_id
    )
    found = sorted(rows, key=lambda o: (o.group.name, o.position))
    if len(found) != len(prices):
        raise Refused(f"Un choix n'est pas proposé pour {item.name}.", code="OPTION_INCONNUE")
    for option in found:
        option.price = prices[str(option.pk)]
    return found


def kept_price(price, currency) -> Decimal:
    amount = Decimal(price)
    if amount < 0 or money.quantize(amount, currency) != amount:
        raise Refused("Prix invalide pour cette devise.", code="PRIX_INVALIDE")
    return amount


def _chosen(item, option_ids) -> list[Option]:
    """Choix valables pour l'article, groupe par groupe (3.3)."""
    ids = {str(pk) for pk in option_ids}
    result = []
    links = item.group_links.select_related("group").order_by("position")
    for link in links:
        group = link.group
        active = group.options.filter(status=RecordStatus.ACTIVE).order_by("position")
        picked = [o for o in active if str(o.pk) in ids]
        if len(picked) < group.minimum:
            raise Refused(
                f"{item.name} : choisissez {group.name.lower()} ({group.minimum} au moins).",
                code="OPTION_OBLIGATOIRE",
            )
        if group.maximum is not None and len(picked) > group.maximum:
            raise Refused(
                f"{item.name} : {group.maximum} choix au plus pour {group.name.lower()}.",
                code="OPTION_EN_TROP",
            )
        for option in picked:
            option.group = group
        result += picked
    if len(result) != len(ids):
        raise Refused(f"Un choix n'est pas proposé pour {item.name}.", code="OPTION_INCONNUE")
    return result


def _price(item, unit_price, order, actor) -> Decimal:
    if not item.open_price:
        # L'heure de saisie fait foi, pas celle du paiement (3.5).
        price = menu.price_at(item, order.outlet_id, local_now(order.establishment_id))
        if unit_price is not None and Decimal(unit_price) != price:
            raise Refused(f"Le prix de {item.name} est fixé par la carte.", code="PRIX_FIXE")
        return price
    if unit_price is None:
        if item.price is None:
            raise Refused(f"Saisissez le prix de {item.name}.", code="PRIX_OBLIGATOIRE")
        return item.price
    amount = Decimal(unit_price)
    if amount != item.price and not actor.may_price:
        raise PermissionRefused("Vous n'avez pas le droit de saisir un prix libre.")
    if amount < 0 or money.quantize(amount, order.currency) != amount:
        raise Refused("Prix invalide pour cette devise.", code="PRIX_INVALIDE")
    return amount


def sales_family(order, item) -> str:
    """À emporter, la famille de vente peut différer, donc la taxe (décision C5)."""
    own = item.category.sales_family
    return (item.takeaway_family or own) if order.mode == Mode.TAKEAWAY else own


def _taxes(order, family) -> list[dict]:
    found = taxes.applicable(
        establishment_id=order.establishment_id,
        family=family,
        on_date=today(order.establishment_id),
    )
    return [
        {
            "code": tax.code,
            "name": tax.name,
            "kind": tax.kind,
            "mode": tax.mode,
            "rate": str(rate.value),
            "currency": rate.currency,
            "compound": tax.compound,
        }
        for tax, rate in found
    ]


def _set_options(line, chosen) -> None:
    """Un choix gardé garde aussi le prix copié à sa première saisie."""
    kept = {o.option_id: o for o in line.options.all()}
    line.options.exclude(option_id__in=[o.pk for o in chosen]).delete()
    for position, option in enumerate(chosen):
        row = kept.get(option.pk) or OrderLineOption(
            line=line,
            option=option,
            name=option.name,
            kind=option.group.kind,
            price=option.price if option.group.kind == OptionGroup.Kind.CHOICE else 0,
        )
        row.position = position
        row.save()


def _signature(line_values, options):
    return (
        *(line_values[f] for f in ("unit_price", "name", "sales_family", "taxes")),
        *(line_values[f] for f in ("guest", "course", "note", "allergy")),
        sorted((str(pk), Decimal(price)) for pk, price in options),
    )


def _same(order, item, actor, values, chosen):
    """Ligne identique déjà saisie par la même personne : la quantité s'y ajoute."""
    wanted = _signature(values, [(o.pk, o.price) for o in chosen])
    rows = order.lines.filter(
        item=item, menu=None, created_by_id=actor.user_id, status=OrderLine.Status.ENTERED
    )
    # Une unité de plus n'hérite pas d'une remise déjà accordée.
    rows = rows.exclude(pk__in=LineDiscount.objects.filter(withdrawn_at=None).values("line"))
    rows = rows.prefetch_related("options")
    for line in rows:
        options = [(o.option_id, o.price) for o in line.options.all()]
        if _signature(vars(line), options) == wanted:
            return line
    return None


def _guest(order, guest) -> None:
    if guest and order.covers and guest > order.covers:
        raise Refused(f"Cette commande compte {order.covers} couverts.", code="CONVIVE_INCONNU")


def _quantity(line_total) -> None:
    if line_total > MAX_QUANTITY:
        raise Refused(f"{MAX_QUANTITY} au plus par ligne.", code="QUANTITE_INVALIDE")


def already_received(order, operation_id) -> bool:
    known = OrderOperation.objects.filter(operation_id=operation_id).first()
    if known and known.order_id != order.pk:
        raise Refused("Saisie déjà reçue pour une autre commande.", code="DOUBLON")
    return known is not None


def add_line(
    order_id,
    *,
    actor,
    operation_id,
    item_id,
    quantity=1,
    option_ids=(),
    unit_price=None,
    guest=None,
    course="",
    note="",
    allergy="",
    kept=None,
) -> Order:
    """Ajouter n'écrase rien : aucune version n'est demandée, l'identifiant évite le doublon.

    `kept` : vendu hors ligne, {"unit_price", "options": {id: prix}}. La vente est faite : elle
    garde le prix du terminal, et rien de ce qui manque aujourd'hui ne la refuse (9.3).
    """
    with transaction.atomic():
        order = locked(order_id, actor)
        if already_received(order, operation_id):
            return orders().get(pk=order.pk)
        item = menu.items().filter(pk=item_id, establishment_id=order.establishment_id).first()
        if item is None:
            raise Refused("Article inconnu.", code="ARTICLE_INCONNU")
        if item.is_menu:
            raise Refused(f"Composez {item.name}, étape par étape.", code="MENU_A_COMPOSER")
        _guest(order, guest)
        chosen = kept_options(item, kept["options"]) if kept else _chosen(item, option_ids)
        family = sales_family(order, item)
        values = {
            "name": item.name,
            "unit_price": kept_price(kept["unit_price"], order.currency)
            if kept
            else _price(item, unit_price, order, actor),
            "sales_family": family,
            "taxes": _taxes(order, family),
            "guest": guest,
            "course": course,
            "note": note.strip(),
            "allergy": allergy.strip(),
        }
        entered = order.lines.filter(item=item, status=OrderLine.Status.ENTERED)
        already = entered.aggregate(n=Sum("quantity"))["n"] or 0
        if not kept:
            _check_sale(item, order.outlet, already + quantity)
        line = _same(order, item, actor, values, chosen)
        if line:
            line.quantity += quantity
            _quantity(line.quantity)
            line.save()
        else:
            _quantity(quantity)
            line = OrderLine.objects.create(
                order=order,
                item=item,
                short_name=item.short_name,
                quantity=quantity,
                created_by_id=actor.user_id,
                **values,
            )
            _set_options(line, chosen)
        if item.open_price and values["unit_price"] != item.price:
            audit.record(
                "order.open_price",
                order,
                after={"item": item.name, "price": str(values["unit_price"])},
            )
        OrderOperation.objects.create(order=order, operation_id=operation_id)
        return amended(order)


LINE_FIELDS = {"quantity", "guest", "course", "note", "allergy"}


def _entered(line_id, actor, expected_version):
    order_id = OrderLine.objects.values_list("order_id", flat=True).get(pk=line_id)
    order = locked(order_id, actor, expected_version)
    # Relue sous le verrou : un autre terminal a pu la retirer entre-temps.
    line = order.lines.filter(pk=line_id).first()
    if line is None:
        raise VersionConflict
    if line.status != OrderLine.Status.ENTERED:
        raise Refused(
            "Cette ligne est déjà envoyée : annulez-la et ajoutez-en une autre.",
            code="LIGNE_DEJA_ENVOYEE",
        )
    if line.pk in settled_quantities(order):
        raise Refused("Cette ligne est déjà réglée.", code="LIGNE_REGLEE")
    refuse_free(order, line, line.quantity)
    if active_discount(line):
        raise Refused("Retirez d'abord la remise de cette ligne.", code="LIGNE_REMISEE")
    return order, line


def update_line(line_id, *, actor, expected_version, option_ids=None, **changes) -> Order:
    """Une ligne non envoyée se corrige ; son prix copié ne change pas."""
    unknown = set(changes) - LINE_FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        order, line = _entered(line_id, actor, expected_version)
        item = menu.items().get(pk=line.item_id)
        _guest(order, changes.get("guest"))
        more = changes.get("quantity", line.quantity) - line.quantity
        if more and line.menu_id:
            raise _of_menu(line)
        if more > 0:
            same = order.lines.filter(item=item, status=OrderLine.Status.ENTERED)
            entered = same.aggregate(n=Sum("quantity"))["n"]
            _check_sale(item, order.outlet, entered + more)
        for field, value in changes.items():
            setattr(line, field, value.strip() if isinstance(value, str) else value)
        _quantity(line.quantity)
        line.save()
        if option_ids is not None:
            _set_options(line, _chosen(item, option_ids))
        return amended(order)


def _of_menu(line):
    return Refused(
        f"{line.name} fait partie de {line.menu.name} : retirez le menu entier.",
        code="LIGNE_DE_MENU",
    )


def drop(line) -> None:
    """Efface une ligne non envoyée."""
    if line.bill_lines.exists() or line.discounts.exists():
        # Une ancienne note la cite : la ligne reste, annulée et sans montant.
        line.cancelled_quantity, line.status = line.quantity, OrderLine.Status.CANCELLED
        line.save(update_fields=["cancelled_quantity", "status"])
    else:
        line.delete()


def remove_line(line_id, *, actor, expected_version) -> Order:
    """Avant l'envoi, la ligne disparaît sans trace en cuisine (4.5)."""
    with transaction.atomic():
        order, line = _entered(line_id, actor, expected_version)
        if line.menu_id:
            raise _of_menu(line)
        drop(line)
        return amended(order)


def _give_back(order) -> None:
    """Ouverte par erreur depuis une réservation : les clients sont encore attendus."""
    for row in TableReservation.objects.select_for_update().filter(order=order):
        row.order, row.status = None, TableReservation.Status.UPCOMING
        row.version += 1
        row.save()


def close_cancelled(order, reason) -> None:
    if not order.lines.exists():
        _give_back(order)
    order.status, order.closed_at = Status.CANCELLED, timezone.now()
    order.cancel_reason = reason
    audit.record(
        "order.cancel",
        order,
        before={"status": Status.OPEN, "lines": order.lines.count()},
        after={"status": order.status, "reason": reason},
    )


def cancel(
    order_id, *, actor, expected_version, reason="", prepared=False, approver_id=None
) -> Order:
    """Avant tout envoi, le serveur annule lui-même ; ensuite, il faut le droit ou un accord."""
    from . import discounts, preparation, rooms

    with transaction.atomic():
        order = locked(order_id, actor, expected_version)
        if order.bills.filter(status=Bill.Status.SETTLED).exists():
            raise Refused(  # RG-CMD-04.
                "Une part de cette commande est déjà réglée : passez par un remboursement.",
                code="COMMANDE_PARTIELLEMENT_REGLEE",
            )
        reason = reason.strip()
        if not reason and order.lines.exists():
            raise Refused("Indiquez pourquoi cette commande est annulée.", code="MOTIF_OBLIGATOIRE")
        preparation.cancel_sent(
            order, actor=actor, reason=reason, prepared=prepared, approver_id=approver_id
        )
        rooms.withdraw_all(order, actor)
        discounts.withdraw_all(order, actor)
        close_cancelled(order, reason)
        return amended(order)


# Lecture.


def priced(order) -> list[dict]:
    """Lignes de la commande avec leurs montants, calculés par le Socle.

    Chacun garde les taxes et les taux copiés à la saisie. Prix taxes comprises : elles en sont
    extraites, même celles que le pays ajoute d'habitude au hors-taxe (décision 0046). Ce qu'un
    séjour comprend et ce qui est offert ne comptent pas : `payable` est la quantité restante.
    `full_*` sont les montants d'avant la remise.
    """
    result = []
    lines = order.lines.select_related("item", "menu").prefetch_related(
        "options", "cancellations", "inclusions", "discounts"
    )

    def detail(line, payable, unit, less=ZERO):
        return taxes.calculate(
            [taxes.Line(payable, unit, line.sales_family, taxes=line.taxes, discount_amount=less)],
            establishment_id=order.establishment_id,
            currency=order.currency,
            on_date=order.business_date,
            prices_include_tax=order.prices_include_tax,
        )["lines"][0]

    for line in lines.order_by("created_at", "id"):
        options = sorted(line.options.all(), key=lambda o: o.position)
        unit = line.unit_price + sum((o.price for o in options), ZERO)
        row = {"line": line, "options": options, "unit": unit, "taxes": []}
        row["included"] = [r for r in line.inclusions.all() if r.withdrawn_at is None]
        discount = active_discount(line)
        payable = line.active_quantity - sum(r.quantity for r in row["included"])
        payable -= offered_quantity(discount)
        less = min(reduction(discount, payable, order.currency), payable * unit)
        row |= {"total_ht": ZERO, "total": ZERO, "full_ht": ZERO, "full_total": ZERO}
        row |= {"payable": payable, "discount": discount, "less": less}
        if payable and unit:
            full = detail(line, payable, unit)
            row |= {"full_ht": full["total_ht"], "full_total": full["total"]}
            if less < payable * unit:  # Entièrement remisée, la ligne n'a plus ni prix ni taxe.
                net = detail(line, payable, unit, less) if less else full
                row |= {key: net[key] for key in ("total_ht", "total", "taxes")}
        result.append(row)
    return result


def summary(order) -> dict:
    """Lignes et total à payer. Prix hors taxes : la taxe s'ajoute au sous-total."""
    rows = priced(order)
    zero = money.quantize(0, order.currency)
    total = sum((row["total"] for row in rows), zero)
    totals = {"subtotal": None, "tax": None}
    if not order.prices_include_tax:
        subtotal = sum((row["total_ht"] for row in rows), zero)
        totals = {"subtotal": subtotal, "tax": total - subtotal}
    people = [order.server_id]
    for row in rows:
        people.append(row["line"].created_by_id)
        for cancelled in row["line"].cancellations.all():
            people += [cancelled.requested_by_id, cancelled.approved_by_id]
        if row["discount"]:
            people += [row["discount"].requested_by_id, row["discount"].approved_by_id]
    return {
        "lines": [
            {
                **row,
                "by": row["line"].created_by_id,
                "amount": money.quantize(row["unit"] * row["payable"], order.currency)
                - row["less"],
            }
            for row in rows
        ],
        "names": names(people),
        "total": total,
        **totals,
    }


def popular(outlet) -> list:
    """Articles les plus commandés du lieu ces trente derniers jours (EF-POS-16)."""
    since = today(outlet.establishment_id) - datetime.timedelta(days=POPULAR_DAYS)
    rows = (
        OrderLine.objects.filter(order__outlet=outlet, order__business_date__gte=since)
        .exclude(order__status=Status.CANCELLED)
        .values("item_id")
        .annotate(sold=Sum(F("quantity") - F("cancelled_quantity")))
        .filter(sold__gt=0)
        .order_by("-sold", "item_id")
    )
    return [row["item_id"] for row in rows[:POPULAR_COUNT]]


def sale_menu(outlet) -> dict:
    """Ce que la tablette propose : ni article hors horaire, ni article d'un autre lieu."""
    state = menu.SaleState(outlet.establishment_id, outlet.pk)
    rows = (
        menu.with_steps(menu.items())
        .filter(establishment_id=outlet.establishment_id, status=RecordStatus.ACTIVE)
        .order_by("category__display_order", "category__name", "display_order", "name")
    )
    items = []
    for item in rows:
        links = {link.outlet_id for link in item.outlet_links.all()}
        if (links and outlet.pk not in links) or set(state.blockers(item)) - {"epuise"}:
            continue  # Un article épuisé reste montré, marqué comme tel.
        items.append(item)
    groups = OptionGroup.objects.filter(
        establishment_id=outlet.establishment_id, status=RecordStatus.ACTIVE
    ).prefetch_related("options")
    return {
        "state": state,
        "items": items,
        "categories": list(dict.fromkeys(item.category for item in items)),
        "groups": groups,
        "popular": popular(outlet),
    }


def open_in(outlet):
    """Avec ce que le serveur doit voir du plan : un plat prêt, une saisie jamais envoyée."""
    ready = PreparationTicket.objects.filter(
        order=OuterRef("pk"), status=PreparationTicket.Status.READY
    )
    unsent = OrderLine.objects.filter(order=OuterRef("pk"), status=OrderLine.Status.ENTERED)
    asked = Bill.objects.filter(order=OuterRef("pk"), status=Bill.Status.OPEN)
    return (
        orders()
        .filter(outlet=outlet, status=Status.OPEN)
        .annotate(ready=Exists(ready), unsent=Exists(unsent), billed=Exists(asked))
        .order_by("opened_at")
    )


def _progress(order) -> str:
    """Où en est une commande à emporter ou en chambre."""
    states = {ticket.status for ticket in order.tickets.all()}
    lines = {line.status for line in order.lines.all()} - {OrderLine.Status.CANCELLED}
    if not lines or OrderLine.Status.ENTERED in lines:
        return "a_envoyer"
    if states & {PreparationTicket.Status.SENT, PreparationTicket.Status.STARTED}:
        return "en_preparation"
    return "prete" if PreparationTicket.Status.READY in states else "remise"


def scheduled(establishment_id) -> list:
    """À emporter et en chambre, par heure (E95) : tout ce qui n'est pas à la fois payé et remis."""
    waiting = PreparationTicket.objects.filter(order=OuterRef("pk")).exclude(
        status__in=[PreparationTicket.Status.SERVED, PreparationTicket.Status.CANCELLED]
    )
    rows = (
        orders()
        .filter(establishment_id=establishment_id, mode__in=[Mode.TAKEAWAY, Mode.ROOM])
        .filter(Q(status=Status.OPEN) | Q(status=Status.CLOSED) & Exists(waiting))
        .prefetch_related("tickets", "lines")
        .order_by("due_at", "number")
    )
    found = list(rows)
    for order in found:
        order.progress = _progress(order)
    return found


def pending(establishment_id) -> list[str]:
    """Une commande ouverte empêche de désactiver le module (14.3)."""
    count = Order.objects.filter(establishment_id=establishment_id, status=Status.OPEN).count()
    return [f"{count} commande(s) ouverte(s)"] if count else []
