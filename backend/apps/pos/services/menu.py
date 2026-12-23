"""Carte (sections 3.2, 3.3 et 3.6) : familles, options, articles et leur disponibilité."""

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Prefetch

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, domain_events, events, files, images
from apps.socle.models import SalesFamily
from apps.socle.services import money, taxes

from ..models import (
    Category,
    MenuItem,
    MenuItemOptionGroup,
    MenuItemOutlet,
    MenuStep,
    MenuStepItem,
    Option,
    OptionGroup,
    Outlet,
    PriceRule,
    RecordStatus,
    Station,
)
from . import common
from .clock import local_now, minutes, offline, today

ACTIVE = RecordStatus.ACTIVE
CATEGORY_FIELDS = {
    "name",
    "translations",
    "color",
    "sales_family",
    "station_id",
    "display_order",
}
GROUP_FIELDS = {"name", "kind", "minimum", "maximum"}
ITEM_FIELDS = {
    "category_id",
    "name",
    "short_name",
    "translations",
    "description",
    "allergens",
    "price",
    "open_price",
    "is_menu",
    "takeaway_family",
    "meal",
    "prepared",
    "station_id",
    "hours",
    "display_order",
}
# Allergènes à déclaration usuelle : une liste fermée évite les orthographes multiples.
ALLERGENS = (
    "gluten",
    "crustaces",
    "oeufs",
    "poisson",
    "arachides",
    "soja",
    "lait",
    "fruits_a_coque",
    "celeri",
    "moutarde",
    "sesame",
    "sulfites",
    "lupin",
    "mollusques",
)
PHOTO_SIZE = (800, 800)
SHORT = 30


def _allowed(changes, fields):
    unknown = set(changes) - fields
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")


def _trimmed(changes, *fields):
    for field in fields:
        if field in changes:
            changes[field] = changes[field].strip()


def _family(code):
    if not SalesFamily.objects.filter(code=code).exists():
        raise Refused(f"Famille de vente inconnue : {code}.", code="FAMILLE_INCONNUE")


def _station(station_id, establishment_id):
    station = Station.objects.filter(pk=station_id, establishment_id=establishment_id).first()
    if station is None:
        raise Refused("Poste de préparation inconnu.", code="POSTE_INCONNU")
    if station.status != ACTIVE:
        raise Refused(f"Le poste {station.name} est archivé.", code="POSTE_ARCHIVE")


def _price(value, establishment_id) -> Decimal:
    """Prix à la précision de la devise de l'établissement."""
    currency = Establishment.objects.values_list("main_currency", flat=True).get(
        pk=establishment_id
    )
    amount = Decimal(value)
    if amount < 0:
        raise Refused("Un prix n'est pas négatif.", code="PRIX_INVALIDE")
    if money.quantize(amount, currency) != amount:
        raise Refused(f"Trop de décimales pour un prix en {currency}.", code="PRIX_INVALIDE")
    return amount


# Familles de la carte.


def _category_duplicate(name):
    return f"La famille {name} existe déjà."


def _check_category(establishment_id, values):
    _trimmed(values, "name")
    if "sales_family" in values:
        _family(values["sales_family"])
    if values.get("station_id"):
        _station(values["station_id"], establishment_id)


def create_category(*, establishment_id, **values) -> Category:
    _allowed(values, CATEGORY_FIELDS)
    _check_category(establishment_id, values)
    with transaction.atomic():
        category = Category(establishment_id=establishment_id, **values)
        common.save(category, _category_duplicate(category.name))
        audit.record(
            "category.create",
            category,
            after={"name": category.name, "sales_family": category.sales_family},
        )
    return category


def update_category(category_id, *, expected_version, **changes) -> Category:
    _allowed(changes, CATEGORY_FIELDS)
    with transaction.atomic():
        category = common.locked(Category, category_id, expected_version)
        _check_category(category.establishment_id, changes)
        common.apply(
            category,
            changes,
            action="category.edit",
            duplicate=_category_duplicate(changes.get("name", category.name)),
        )
    return Category.objects.select_related("station").get(pk=category.pk)


def _category_items(category):
    items = category.items.filter(status=ACTIVE).order_by("name")
    return [f"articles encore actifs : {common.names(items)}"] if items else []


def _archived_station(row):
    if row.station_id and row.station.status != ACTIVE:
        return [f"le poste {row.station.name} est archivé"]
    return []


def set_category_archived(category_id, archived: bool) -> Category:
    return common.set_archived(
        Category,
        category_id,
        archived,
        resource="category",
        duplicate="Une famille active porte déjà ce nom.",
        blockers=_category_items,
        needs=_archived_station,
    )


# Groupes d'options (3.3).


def _set_options(group, rows) -> None:
    """La liste reçue remplace l'ancienne ; un choix absent est archivé, pas effacé."""
    existing = {str(o.pk): o for o in group.options.filter(status=ACTIVE)}
    kept, seen = set(), set()
    for position, row in enumerate(rows):
        name = row["name"].strip()
        if name.casefold() in seen:
            raise Refused(f"Le choix {name} est présent deux fois.", code="OPTION_EN_DOUBLE")
        seen.add(name.casefold())
        price = _price(row.get("price") or 0, group.establishment_id)
        if group.kind == OptionGroup.Kind.REMOVAL and price:
            raise Refused("Un retrait ne change pas le prix.", code="PRIX_INVALIDE")
        option = existing.get(str(row.get("id") or ""))
        if row.get("id") and option is None:
            raise Refused("Ce choix n'est plus dans le groupe.", code="OPTION_INCONNUE")
        option = option or Option(group=group)
        option.name, option.price, option.position = name, price, position
        option.save()
        kept.add(option.pk)
    group.options.filter(status=ACTIVE).exclude(pk__in=kept).update(status=RecordStatus.ARCHIVED)


def _check_group(group) -> None:
    count = group.options.filter(status=ACTIVE).count()
    if not count:
        raise Refused("Un groupe contient au moins un choix.", code="GROUPE_INVALIDE")
    if group.minimum > count:
        raise Refused(
            f"Le groupe demande {group.minimum} choix mais n'en propose que {count}.",
            code="GROUPE_INVALIDE",
        )
    if group.kind == OptionGroup.Kind.REMOVAL and group.minimum:
        raise Refused("Un retrait n'est jamais obligatoire.", code="GROUPE_INVALIDE")


def _bounds(minimum, maximum) -> None:
    """Avant l'écriture : la base refuserait la ligne sans message lisible."""
    if maximum is not None and (maximum < 1 or maximum < minimum):
        raise Refused("Le maximum est au moins 1 et au moins le minimum.", code="GROUPE_INVALIDE")


def _summary(group) -> list[dict]:
    options = group.options.filter(status=ACTIVE).order_by("position")
    return [{"name": o.name, "price": str(o.price)} for o in options]


GROUP_DUPLICATE = "Un groupe d'options actif porte déjà ce nom."


def create_group(*, establishment_id, options, **values) -> OptionGroup:
    _allowed(values, GROUP_FIELDS)
    _trimmed(values, "name")
    _bounds(values.get("minimum", 0), values.get("maximum"))
    with transaction.atomic():
        group = OptionGroup(establishment_id=establishment_id, **values)
        common.save(group, GROUP_DUPLICATE)
        _set_options(group, options)
        _check_group(group)
        audit.record(
            "option_group.create", group, after={"name": group.name, "options": _summary(group)}
        )
    return group


def update_group(group_id, *, expected_version, options=None, **changes) -> OptionGroup:
    _allowed(changes, GROUP_FIELDS)
    _trimmed(changes, "name")
    with transaction.atomic():
        group = common.locked(OptionGroup, group_id, expected_version)
        _bounds(changes.get("minimum", group.minimum), changes.get("maximum", group.maximum))
        before = _summary(group)
        common.apply(group, changes, action="option_group.edit", duplicate=GROUP_DUPLICATE)
        if options is not None:
            _set_options(group, options)
            audit.record(
                "option_group.options",
                group,
                before={"options": before},
                after={"options": _summary(group)},
            )
        elif group.kind == OptionGroup.Kind.REMOVAL and any(Decimal(o["price"]) for o in before):
            raise Refused("Un retrait ne change pas le prix.", code="PRIX_INVALIDE")
        _check_group(group)
    return group


def _group_items(group):
    items = MenuItem.objects.filter(group_links__group=group, status=ACTIVE).order_by("name")
    return [f"proposé sur {common.names(items)}"] if items else []


def set_group_archived(group_id, archived: bool) -> OptionGroup:
    return common.set_archived(
        OptionGroup,
        group_id,
        archived,
        resource="option_group",
        duplicate=GROUP_DUPLICATE,
        blockers=_group_items,
    )


# Articles (3.2).


def _hours(rows) -> list[dict]:
    result = []
    for row in rows or []:
        days = sorted(set(row["days"]))
        if not days or days[0] < 1 or days[-1] > 7:
            raise Refused("Choisissez au moins un jour de vente.", code="HORAIRE")
        if row["start"] == row["end"]:
            raise Refused("Un horaire de vente a une durée.", code="HORAIRE")
        result.append({"days": days, "start": row["start"], "end": row["end"]})
    return result


def _category(category_id, establishment_id) -> None:
    category = Category.objects.filter(pk=category_id, establishment_id=establishment_id).first()
    if category is None:
        raise Refused("Famille de la carte inconnue.", code="FAMILLE_INCONNUE")
    if category.status != ACTIVE:
        raise Refused(f"La famille {category.name} est archivée.", code="FAMILLE_ARCHIVEE")


def _check_item(establishment_id, values) -> None:
    _trimmed(values, "name", "short_name", "description")
    if "category_id" in values:
        _category(values["category_id"], establishment_id)
    if values.get("price") is not None:
        values["price"] = _price(values["price"], establishment_id)
    if values.get("takeaway_family"):
        _family(values["takeaway_family"])
    if values.get("station_id"):
        _station(values["station_id"], establishment_id)
    if "hours" in values:
        values["hours"] = _hours(values["hours"])
    if "allergens" in values:
        values["allergens"] = [a for a in ALLERGENS if a in set(values["allergens"])]


def _set_outlets(item, ids) -> None:
    ids = {str(pk) for pk in ids}
    known = Outlet.objects.filter(pk__in=ids, establishment_id=item.establishment_id)
    if known.count() != len(ids):
        raise Refused("Point de vente inconnu.", code="POINT_DE_VENTE_INCONNU")
    item.outlet_links.exclude(outlet_id__in=ids).delete()
    present = {str(pk) for pk in item.outlet_links.values_list("outlet_id", flat=True)}
    for pk in ids - present:
        MenuItemOutlet.objects.create(item=item, outlet_id=pk)


def _set_groups(item, ids) -> None:
    """Groupes dans l'ordre reçu ; un groupe archivé déjà en place n'est pas remis."""
    ids = list(dict.fromkeys(str(pk) for pk in ids))
    known = OptionGroup.objects.filter(
        pk__in=ids, establishment_id=item.establishment_id, status=ACTIVE
    )
    if known.count() != len(ids):
        raise Refused("Groupe d'options inconnu ou archivé.", code="GROUPE_INCONNU")
    item.group_links.all().delete()
    for position, pk in enumerate(ids):
        MenuItemOptionGroup.objects.create(item=item, group_id=pk, position=position)


# Prix par lieu et par période (EF-POS-05).

DAY, WEEK = 24 * 60, 7 * 24 * 60


def _slots(row) -> list[tuple[int, int]]:
    """Plages de la semaine, en minutes depuis lundi ; celle qui passe dimanche minuit se coupe."""
    result = []
    start, end = minutes(row["start"]), minutes(row["end"])
    for day in row["days"]:
        first = (day - 1) * DAY + start
        last = first + (end - start) % DAY
        result.append((first, min(last, WEEK)))
        if last > WEEK:
            result.append((0, last - WEEK))
    return result


def _price_rules(rows, establishment_id) -> list[PriceRule]:
    """Contrôle la grille ; deux périodes d'un même lieu ne se chevauchent pas (RG-CAR-04)."""
    known = {str(pk): pk for pk in _outlet_ids(establishment_id)}
    taken, result = {}, []
    for row in rows:
        outlet_id = str(row.get("outlet_id") or "")
        if outlet_id and outlet_id not in known:
            raise Refused("Point de vente inconnu.", code="POINT_DE_VENTE_INCONNU")
        period = {"days": [], "start": "", "end": ""}
        if row.get("start") or row.get("end") or row.get("days"):
            if not (row.get("start") and row.get("end")):
                raise Refused("Une période a un début et une fin.", code="HORAIRE")
            [period] = _hours([row])
        elif not outlet_id:
            raise Refused(
                "Un prix particulier vaut pour un lieu, une période, ou les deux.",
                code="PRIX_INVALIDE",
            )
        # Sans période, une seule plage impossible à croiser avec les autres : le lieu lui-même.
        slots = _slots(period) if period["start"] else [(-1, 0)]
        others = taken.setdefault(outlet_id, [])
        if any(a < d and c < b for a, b in slots for c, d in others):
            raise Refused(
                "Deux prix particuliers se chevauchent pour le même lieu.", code="PRIX_CHEVAUCHES"
            )
        others += slots
        price = _price(row["price"], establishment_id)
        result.append(PriceRule(outlet_id=known.get(outlet_id), price=price, **period))
    return result


def _outlet_ids(establishment_id):
    return Outlet.objects.filter(establishment_id=establishment_id).values_list("pk", flat=True)


def _grid(rules) -> list[dict]:
    """Grille lisible dans le journal."""
    return [
        {
            "outlet_id": str(r.outlet_id) if r.outlet_id else None,
            "days": r.days,
            "start": r.start,
            "end": r.end,
            "price": common.plain(r.price.normalize()),
        }
        for r in rules
    ]


def _set_price_rules(item, rows) -> None:
    rules = _price_rules(rows, item.establishment_id)
    before = _grid(item.price_rules.order_by("created_at", "id"))
    after = _grid(rules)
    if before == after:
        return
    item.price_rules.all().delete()
    for rule in rules:
        rule.item = item
        rule.save()
    audit.record("menu_item.prices", item, before={"prices": before}, after={"prices": after})


def price_at(item, outlet_id, at: datetime.datetime) -> Decimal | None:
    """Prix en vigueur : lieu et période, puis période, puis lieu, puis base (3.5)."""
    if item.price is None or item.open_price:
        return item.price
    best, rank = item.price, 0
    for rule in item.price_rules.all():
        if rule.outlet_id and rule.outlet_id != outlet_id:
            continue
        period = {"days": rule.days, "start": rule.start, "end": rule.end}
        if rule.start and not within([period], at):
            continue
        found = (2 if rule.start else 0) + (1 if rule.outlet_id else 0)
        if found > rank:
            best, rank = rule.price, found
    return best


# Menus composés (EF-POS-04).


def _steps_summary(item) -> list[dict]:
    return [
        {
            "name": step.name,
            "choices": [
                {"item": choice.item.name, "supplement": common.plain(choice.supplement)}
                for choice in step.choices.select_related("item").order_by("position")
            ],
        }
        for step in item.steps.order_by("position")
    ]


def _set_steps(item, rows) -> None:
    """La composition reçue remplace l'ancienne : une vente garde ses propres lignes."""
    if not item.is_menu:
        if rows:
            raise Refused("Seul un menu composé a des étapes.", code="MENU_INVALIDE")
        return
    if not rows:
        raise Refused("Un menu composé a au moins une étape.", code="MENU_INVALIDE")
    wanted = {str(choice["item_id"]) for row in rows for choice in row["choices"]}
    known = {
        str(row.pk): row
        for row in MenuItem.objects.filter(
            pk__in=wanted, establishment_id=item.establishment_id, status=ACTIVE, is_menu=False
        )
    }
    if len(known) != len(wanted):
        raise Refused(
            "Un article proposé est inconnu, archivé, ou est lui-même un menu.",
            code="ARTICLE_INCONNU",
        )
    before = _steps_summary(item)
    item.steps.all().delete()
    for position, row in enumerate(rows):
        ids = [str(choice["item_id"]) for choice in row["choices"]]
        if not ids or len(set(ids)) != len(ids):
            raise Refused(
                f"« {row['name']} » propose des articles, chacun une seule fois.",
                code="MENU_INVALIDE",
            )
        step = MenuStep.objects.create(
            menu=item, name=row["name"].strip(), course=row.get("course") or "", position=position
        )
        for place, choice in enumerate(row["choices"]):
            MenuStepItem.objects.create(
                step=step,
                item=known[str(choice["item_id"])],
                supplement=_price(choice.get("supplement") or 0, item.establishment_id),
                position=place,
            )
    after = _steps_summary(item)
    if before != after:
        audit.record("menu_item.steps", item, before={"steps": before}, after={"steps": after})


def _check_menu(item) -> None:
    """Un menu a un prix fixe ; options, poste et repas sont ceux de ses articles."""
    if item.price is None or item.open_price:
        raise Refused("Un menu composé a un prix fixe.", code="PRIX_OBLIGATOIRE")
    if item.group_links.exists():
        raise Refused("Les options sont celles des articles du menu.", code="MENU_INVALIDE")
    if item.meal:
        raise Refused("Le repas compris se règle sur les articles du menu.", code="MENU_INVALIDE")


def _in_use(item):
    menus = MenuItem.objects.filter(steps__choices__item=item, status=ACTIVE).distinct()
    menus = menus.order_by("name")
    found = [f"proposé dans {common.names(menus)}"] if menus else []
    trays = Outlet.objects.filter(tray_item=item, status=ACTIVE).order_by("name")
    if trays:
        found.append(f"supplément de plateau de {common.names(trays)}")
    return found


def _item_duplicate(name):
    return f"Un article actif s'appelle déjà {name}."


def get_item(item_id) -> MenuItem:
    return with_steps(items()).get(pk=item_id)


def items():
    return MenuItem.objects.select_related("category__station", "station").prefetch_related(
        "outlet_links", "group_links", "price_rules"
    )


def with_steps(rows):
    """Avec la composition des menus, telle qu'elle se propose."""
    choices = MenuStepItem.objects.select_related("item").order_by("position")
    choices = choices.prefetch_related("item__group_links")
    steps = MenuStep.objects.order_by("position").prefetch_related(
        Prefetch("choices", queryset=choices)
    )
    return rows.prefetch_related(Prefetch("steps", queryset=steps))


def create_item(
    *, establishment_id, outlet_ids=(), group_ids=(), price_rules=(), steps=(), **values
) -> MenuItem:
    _allowed(values, ITEM_FIELDS)
    _check_item(establishment_id, values)
    values["short_name"] = values.get("short_name") or values["name"][:SHORT]
    with transaction.atomic():
        item = MenuItem(establishment_id=establishment_id, **values)
        common.save(item, _item_duplicate(item.name))
        _set_outlets(item, outlet_ids)
        _set_groups(item, group_ids)
        _set_price_rules(item, price_rules)
        _set_steps(item, steps)
        if item.is_menu:
            _check_menu(item)
        audit.record(
            "menu_item.create", item, after={"name": item.name, "price": common.plain(item.price)}
        )
        events.emit("menu.changed")
    return get_item(item.pk)


def update_item(
    item_id,
    *,
    expected_version,
    outlet_ids=None,
    group_ids=None,
    price_rules=None,
    steps=None,
    **changes,
) -> MenuItem:
    """Une vente garde son prix copié : modifier la carte ne la change pas (RG-CAR-03)."""
    _allowed(changes, ITEM_FIELDS)
    with transaction.atomic():
        item = common.locked(MenuItem, item_id, expected_version)
        _check_item(item.establishment_id, changes)
        if changes.get("is_menu", item.is_menu) != item.is_menu:
            raise Refused(
                "Un article ne devient pas un menu : créez-en un nouveau.", code="MENU_INVALIDE"
            )
        if "short_name" in changes:
            name = changes.get("name", item.name)
            changes["short_name"] = changes["short_name"] or name[:SHORT]
        if outlet_ids is not None:
            _set_outlets(item, outlet_ids)
        if group_ids is not None:
            _set_groups(item, group_ids)
        if price_rules is not None:
            _set_price_rules(item, price_rules)
        if steps is not None:
            _set_steps(item, steps)
        common.apply(
            item,
            changes,
            action="menu_item.edit",
            duplicate=_item_duplicate(changes.get("name", item.name)),
        )
        if item.is_menu:
            _check_menu(item)
        events.emit("menu.changed")
    return get_item(item.pk)


def _item_needs(item):
    found = _archived_station(item)
    if item.category.status != ACTIVE:
        found.append(f"la famille {item.category.name} est archivée")
    archived = OptionGroup.objects.filter(item_links__item=item, status=RecordStatus.ARCHIVED)
    if archived:
        found.append(f"options archivées : {common.names(archived)}")
    return found


def set_item_archived(item_id, archived: bool) -> MenuItem:
    with transaction.atomic():
        name = MenuItem.objects.values_list("name", flat=True).get(pk=item_id)
        common.set_archived(
            MenuItem,
            item_id,
            archived,
            resource="menu_item",
            duplicate=_item_duplicate(name),
            blockers=_in_use,
            needs=_item_needs,
        )
        events.emit("menu.changed")
    return get_item(item_id)


# Photo.


def set_photo(item_id, content: bytes | None) -> MenuItem:
    image = images.clean(content, size=PHOTO_SIZE, kind="JPEG") if content is not None else None
    with transaction.atomic():
        item = MenuItem.objects.select_for_update().get(pk=item_id)
        previous = item.photo
        item.photo = (
            files.store(image, name="photo.jpg", content_type="image/jpeg") if image else None
        )
        # Pas de nouvelle version : la fiche ouverte à côté garde ses modifications.
        item.save()
        audit.record(
            "menu_item.photo",
            item,
            before={"photo": previous is not None},
            after={"photo": item.photo is not None},
        )
        if previous is not None:  # Aucun document ne la cite : elle s'efface.
            files.remove(previous)
    return get_item(item.pk)


# Disponibilité (EF-POS-02) et mise en vente (RG-CAR-02).


def availability(item, day: datetime.date) -> tuple[bool, int | None]:
    """(épuisé, quantité restante) : passé sa journée, l'état revient de lui-même à disponible."""
    if item.availability_day is not None and item.availability_day < day:
        return False, None
    return item.sold_out or item.remaining_quantity == 0, item.remaining_quantity


def set_availability(item_id, *, sold_out, remaining_quantity=None, until_further_notice=False):
    if sold_out:
        remaining_quantity = None
    with transaction.atomic():
        item = MenuItem.objects.select_for_update().get(pk=item_id)
        if item.status != ACTIVE:
            raise Refused("Cet article est archivé.", code="ARTICLE_ARCHIVE")
        if item.is_menu and remaining_quantity is not None:
            raise Refused(
                "La quantité restante se suit sur les articles du menu.", code="MENU_INVALIDE"
            )
        day = today(item.establishment_id)
        was_out, was_left = availability(item, day)
        limited = sold_out or remaining_quantity is not None
        item.sold_out = sold_out
        item.remaining_quantity = remaining_quantity
        item.availability_day = day if limited and not until_further_notice else None
        # Pas de nouvelle version : marquer « épuisé » ne gêne pas qui modifie la fiche.
        item.save()
        now_out, _ = availability(item, day)
        audit.record(
            "menu_item.availability",
            item,
            before={"sold_out": was_out, "remaining": was_left},
            after={"sold_out": now_out, "remaining": remaining_quantity},
        )
        if now_out and not was_out:
            _sold_out(item)
        events.emit("menu.changed")
    return get_item(item.pk)


def take(wanted: dict) -> None:
    """Retire de la quantité restante ce qui part en préparation (décompte de 3.2).

    Vendu hors ligne, le plat est déjà promis : la quantité s'arrête à zéro sans refus (9.3).
    Verrouillés dans l'ordre : deux envois du dernier article ne passent pas tous les deux.
    """
    changed = False
    for item in MenuItem.objects.select_for_update().filter(pk__in=wanted).order_by("pk"):
        out, left = availability(item, today(item.establishment_id))
        quantity = wanted[item.pk]
        if offline():
            quantity = min(quantity, left or 0)
        elif out or (left is not None and quantity > left):
            rest = f"il n'en reste que {left}" if left else "article épuisé"
            raise Refused(f"{item.name} : {rest}.", code="ARTICLE_EPUISE")
        if left is None or not quantity:
            continue
        item.remaining_quantity = left - quantity
        item.save(update_fields=["remaining_quantity"])
        changed = True
        if item.remaining_quantity == 0:
            _sold_out(item)
    if changed:
        events.emit("menu.changed")


def give_back(item_id, quantity) -> None:
    """Annulé avant d'être préparé : la quantité redevient disponible, si elle est suivie."""
    item = MenuItem.objects.select_for_update().get(pk=item_id)
    _, left = availability(item, today(item.establishment_id))
    if left is not None:
        item.remaining_quantity = left + quantity
        item.save(update_fields=["remaining_quantity"])
        events.emit("menu.changed")


def _sold_out(item) -> None:
    domain_events.publish(
        "menu_item.sold_out",
        {
            "menu_item_id": str(item.pk),
            "name": item.name,
            "establishment_id": str(item.establishment_id),
        },
        producer="pos",
    )


def in_hours(item, at: datetime.datetime) -> bool:
    return not item.hours or within(item.hours, at)


def within(rows, at: datetime.datetime) -> bool:
    """Une plage qui passe minuit appartient au jour où elle commence."""
    now, day = at.hour * 60 + at.minute, at.isoweekday()
    yesterday = (day - 2) % 7 + 1
    for row in rows:
        start, end = minutes(row["start"]), minutes(row["end"])
        if start < end:
            if day in row["days"] and start <= now < end:
                return True
        elif (day in row["days"] and now >= start) or (yesterday in row["days"] and now < end):
            return True
    return False


class SaleState:
    """État de vente des articles d'un établissement, à un instant donné."""

    def __init__(self, establishment_id, outlet_id=None):
        self.establishment_id = establishment_id
        self.outlet_id = outlet_id  # Vide : la carte, hors de tout lieu.
        self.now = local_now(establishment_id)
        self.day = today(establishment_id)
        self._untaxed = {}

    def availability(self, item):
        return availability(item, self.day)

    def price(self, item):
        return price_at(item, self.outlet_id, self.now) if self.outlet_id else item.price

    def blockers(self, item) -> list[str]:
        """Ce qui empêche de vendre l'article maintenant."""
        found = []
        if item.status != ACTIVE:
            found.append("archive")
        if item.price is None and not item.open_price:
            found.append("sans_prix")
        if self.availability(item)[0]:
            found.append("epuise")
        if not in_hours(item, self.now):
            found.append("hors_horaire")
        return found

    def untaxed(self, family) -> bool:
        """Aucune taxe en vigueur sur la famille : l'écran avertit sans bloquer (décision C4)."""
        if family not in self._untaxed:
            self._untaxed[family] = not taxes.applicable(
                establishment_id=self.establishment_id, family=family, on_date=self.day
            )
        return self._untaxed[family]
