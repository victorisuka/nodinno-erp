"""Points de vente (EF-POS-01) : lieu, caisses du Socle et horaires des services."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.models import CashRegister

from ..models import MenuItem, Order, Outlet, OutletRegister, RecordStatus, Terminal
from . import common, reservations
from .clock import minutes

FIELDS = {"name", "kind", "services", "pay_first", "reservation_notice", "tray_item_id"}
DAY = 24 * 60


def _services(rows) -> list[dict]:
    """Un service peut passer minuit ; deux services ne se chevauchent pas, sinon une vente
    compterait dans les deux rapports."""
    result, taken = [], set()
    for row in rows or []:
        name = row["name"].strip()
        start, end = minutes(row["start"]), minutes(row["end"])
        if start == end:
            raise Refused(f"Le service {name} a la même heure de début et de fin.", code="HORAIRE")
        span = {(start + offset) % DAY for offset in range((end - start) % DAY)}
        if span & taken:
            raise Refused(f"Le service {name} en chevauche un autre.", code="HORAIRE")
        if any(name.casefold() == other["name"].casefold() for other in result):
            raise Refused(f"Le service {name} est présent deux fois.", code="HORAIRE")
        taken |= span
        result.append({"name": name, "start": row["start"], "end": row["end"]})
    return result


def register_ids(outlet) -> list[str]:
    return sorted(str(link.register_id) for link in outlet.register_links.all())


def _set_registers(outlet, ids) -> None:
    ids = {str(pk) for pk in ids}
    known = CashRegister.objects.filter(pk__in=ids, establishment_id=outlet.establishment_id)
    if known.count() != len(ids):
        raise Refused("Caisse inconnue dans cet établissement.", code="CAISSE_INCONNUE")
    used = Terminal.objects.filter(outlet=outlet, register__isnull=False).exclude(
        register_id__in=ids
    )
    used = used.exclude(status=Terminal.Status.REVOKED)
    if used.exists():
        raise Refused(
            f"Changez d'abord la caisse des terminaux {common.names(used)}.", code="CAISSE_UTILISEE"
        )
    outlet.register_links.exclude(register_id__in=ids).delete()
    present = set(register_ids(outlet))
    for pk in ids - present:
        OutletRegister.objects.create(outlet=outlet, register_id=pk)


def _check_tray(outlet, item_id) -> None:
    """Le supplément s'ajoute sans question : ni choix obligatoire, ni prix à saisir."""
    if not item_id:
        return
    item = MenuItem.objects.filter(pk=item_id, establishment_id=outlet.establishment_id).first()
    if item is None or item.status != RecordStatus.ACTIVE:
        raise Refused("Article inconnu.", code="ARTICLE_INCONNU")
    sold_in = {link.outlet_id for link in item.outlet_links.all()}
    if (
        item.is_menu
        or item.open_price
        or item.price is None
        or item.group_links.filter(group__minimum__gt=0).exists()
        or (sold_in and outlet.pk not in sold_in)
    ):
        raise Refused(
            f"{item.name} ne convient pas : il faut un article à prix fixe, vendu ici, sans "
            "choix obligatoire.",
            code="SUPPLEMENT_INVALIDE",
        )


def _duplicate(code):
    return f"Le point de vente {code} existe déjà."


def create(
    *, establishment_id, code, name, kind, services=None, register_ids=(), pay_first=False
) -> Outlet:
    with transaction.atomic():
        outlet = Outlet(
            establishment_id=establishment_id,
            code=code.strip().upper(),
            name=name.strip(),
            kind=kind,
            services=_services(services),
            pay_first=pay_first,
        )
        common.save(outlet, _duplicate(outlet.code))
        _set_registers(outlet, register_ids)
        audit.record(
            "outlet.create", outlet, after={"code": outlet.code, "name": outlet.name, "kind": kind}
        )
    return outlet


def update(outlet_id, *, expected_version, register_ids=None, **changes) -> Outlet:
    """Le code ne change pas : il identifie le lieu dans les rapports."""
    unknown = set(changes) - FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        outlet = common.locked(Outlet, outlet_id, expected_version)
        if "services" in changes:
            changes["services"] = _services(changes["services"])
        if "name" in changes:
            changes["name"] = changes["name"].strip()
        _check_tray(outlet, changes.get("tray_item_id"))
        if register_ids is not None:
            _set_registers(outlet, register_ids)
        common.apply(outlet, changes, action="outlet.edit", duplicate=_duplicate(outlet.code))
    return outlet


def _in_use(outlet):
    used = outlet.terminals.exclude(status=Terminal.Status.REVOKED).order_by("name")
    found = [f"terminaux à déplacer ou à révoquer : {common.names(used)}"] if used else []
    if outlet.orders.filter(status=Order.Status.OPEN).exists():
        found.append("des commandes y sont ouvertes")
    if reservations.expected_in(outlet):
        found.append("des tables y sont réservées")
    return found


def set_archived(outlet_id, archived: bool) -> Outlet:
    return common.set_archived(
        Outlet,
        outlet_id,
        archived,
        resource="outlet",
        duplicate="Ce code est déjà utilisé.",
        blockers=_in_use,
    )
