"""Consommations au point de vente (10.4) : au compte de l'organisateur, ou dans le forfait.

Le point de vente appelle ces fonctions, dans sa transaction : il tient l'addition, ce module
tient la limite, ce qui est compris, et ce que la facture finale reprendra (RG-EXE-02).
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.socle.services import money

from ..models import Booking, TabCharge, TabItem, TabPlan
from . import common, deposits, quotes

Status = Booking.Status
WARNING = "events.tab_warning_percent"
ZERO, HUNDRED = Decimal(0), Decimal(100)
OK, NEAR, REACHED = LEVELS = ("libre", "proche", "atteinte")
# Vendu et pas encore facturé : ce qui se règle ici compte encore.
SOLD = (Status.CONFIRMED, Status.RUNNING, Status.FINISHED)


def _till():
    from apps.pos.services import banquets

    return banquets


# Réglage du dossier.


def view(booking) -> dict:
    """Limite, articles compris, additions rattachées et commandes encore ouvertes."""
    plan = TabPlan.objects.filter(booking=booking).first()
    contract = deposits.contract(booking)
    currency = contract.currency if contract else ""
    return {
        "active": bool(_till().places(booking.establishment_id)),
        "editable": booking.status in SOLD and contract is not None,
        "plan": plan,
        "currency": currency,
        "people": people(booking),
        **_balance(booking, plan, currency),
        "items": _items(booking, plan),
        "charges": list(booking.tab_charges.order_by("on_date", "created_at")),
        "open_orders": open_orders(booking),
    }


def people(booking) -> int:
    return booking.guaranteed or booking.expected


def planned(item, booking) -> int:
    return item.quantity * people(booking) if item.per_person else item.quantity


def _items(booking, plan) -> list[dict]:
    if plan is None:
        return []
    rows = []
    for item in plan.items.order_by("position"):
        total = planned(item, booking)
        rows.append({"item": item, "planned": total, "left": max(total - item.used, 0)})
    return rows


def used(booking, currency) -> Decimal:
    """Total des additions rattachées, taxes comprises."""
    rows = booking.tab_charges.filter(cancelled_at=None).values_list("total", "currency")
    return sum(
        (t if c == currency else money.convert(t, c, currency)["amount"] for t, c in rows), ZERO
    )


def _balance(booking, plan, currency, waiting=ZERO) -> dict:
    """`waiting` : commandes ouvertes, déjà servies et pas encore portées au compte."""
    limit = plan.limit if plan else None
    spent = used(booking, currency)
    if currency:
        spent, limit = money.quantize(spent, currency), limit and money.quantize(limit, currency)
    state = {"limit": limit, "used": spent, "left": None, "level": OK}
    if limit is None:
        return state
    committed = spent + waiting
    percent = parameters.get(WARNING, booking.establishment_id)
    if committed >= limit:
        state["level"] = REACHED
    elif committed * HUNDRED >= limit * percent:
        state["level"] = NEAR
    return {**state, "left": max(limit - committed, ZERO)}


def open_orders(booking) -> list[dict]:
    return _till().open_orders(booking.pk)


def save(booking_id, *, expected_version, limit, items) -> TabPlan:
    """`items` : [{item_id, quantity, per_person}]. `expected_version` vide : premier réglage."""
    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        contract = deposits.contract(booking)
        if booking.status not in SOLD or contract is None:
            raise Refused(
                "Les consommations se règlent une fois l'événement confirmé.", code="NON_VENDU"
            )
        plan = TabPlan.objects.filter(booking=booking).first()
        if (plan and plan.version) != expected_version:
            raise VersionConflict
        spent = used(booking, contract.currency)
        if limit is None and spent or limit is not None and limit < spent:
            raise Refused(
                f"Le compte porte déjà {money.quantize(spent, contract.currency)}"
                f" {contract.currency} : la limite ne descend pas en dessous.",
                code="LIMITE_INVALIDE",
            )
        before = _trace(plan) if plan else None
        if plan is None:
            plan = TabPlan(booking=booking)
        else:
            plan.version += 1
        plan.limit = limit
        plan.save()
        _write_items(booking, plan, items)
        audit.record("event.tab", booking, before=before, after=_trace(plan))
        common.changed()
    return plan


def _trace(plan) -> dict:
    return {
        "limit": None if plan.limit is None else str(plan.limit),
        "items": [
            f"{item.quantity} × {item.item_name}{' par personne' if item.per_person else ''}"
            for item in plan.items.order_by("position")
        ],
    }


def _write_items(booking, plan, rows) -> None:
    old = {item.item_ref: item for item in plan.items.all()}
    if len({row["item_id"] for row in rows}) != len(rows):
        raise Refused("Un article est deux fois dans la liste.", code="ELEMENT_EN_DOUBLE")
    known = _till().names(booking.establishment_id, [row["item_id"] for row in rows])
    for position, row in enumerate(rows, start=1):
        item = old.pop(row["item_id"], None) or TabItem(plan=plan, item_ref=row["item_id"])
        name = known.get(row["item_id"]) or item.item_name
        if not name:
            raise Refused("Article inconnu de la carte.", code="ELEMENT_INCONNU")
        item.item_name, item.position = name, position
        item.quantity, item.per_person = row["quantity"], row["per_person"]
        if planned(item, booking) < item.used:
            raise _started(item)
        item.save()
    for item in old.values():
        if item.used:
            raise _started(item)
        item.delete()


def _started(item) -> Refused:
    return Refused(
        f"{item.item_name} : {item.used} déjà servi(s) dans le forfait.", code="FORFAIT_ENTAME"
    )


# Appelé par le point de vente.


def takes(booking, today) -> bool:
    """L'événement reçoit des consommations : commencé, ou à sa date ; jusqu'à sa facture."""
    if booking.status == Status.CONFIRMED:
        return booking.starts_on <= today
    return booking.status in (Status.RUNNING, Status.FINISHED)


def listed(place_id) -> list[dict]:
    """Événements à servir maintenant : numéro et nom, sans rien du client."""
    today = quotes.today(place_id)
    rows = Booking.objects.filter(
        Q(tab__limit__isnull=False) | Q(tab__items__isnull=False), establishment_id=place_id
    )
    return [
        {"booking_id": row.pk, "number": row.number, "title": row.title}
        for row in rows.filter(status__in=SOLD).distinct().order_by("starts_on", "number")
        if takes(row, today)
    ]


def _served(booking_id, place_id) -> tuple[Booking, TabPlan]:
    """Dossier verrouillé : sa facture attend, ou l'emporte."""
    booking = Booking.objects.select_for_update().get(pk=booking_id, establishment_id=place_id)
    plan = TabPlan.objects.filter(booking=booking).first()
    if plan is None or not takes(booking, quotes.today(place_id)):
        raise Refused(
            "Cet événement ne reçoit pas de consommations maintenant.", code="EVENEMENT_FERME"
        )
    return booking, plan


def join(booking_id, place_id) -> dict:
    booking, _ = _served(booking_id, place_id)
    return {"number": booking.number, "title": booking.title}


def situation(booking_id, place_id, waiting=()) -> dict:
    """Ce que le serveur voit. `waiting` : [(montant, devise)] des commandes ouvertes."""
    booking = Booking.objects.get(pk=booking_id, establishment_id=place_id)
    plan = TabPlan.objects.filter(booking=booking).first()
    contract = deposits.contract(booking)
    currency = contract.currency
    committed = sum(
        (t if c == currency else money.convert(t, c, currency)["amount"] for t, c in waiting), ZERO
    )
    return {
        "booking_id": booking.pk,
        "number": booking.number,
        "title": booking.title,
        "open": plan is not None and takes(booking, quotes.today(place_id)),
        "currency": currency,
        **_balance(booking, plan, currency, committed),
        "waiting": money.quantize(committed, currency),
        "items": [
            {
                "item_id": row["item"].item_ref,
                "name": row["item"].item_name,
                "planned": row["planned"],
                "left": row["left"],
            }
            for row in _items(booking, plan)
        ],
    }


def charge(
    booking_id,
    place_id,
    *,
    bill_ref,
    order_number,
    outlet,
    on_date,
    currency,
    lines,
    user_id,
    approved_by_id=None,
    agreed_name="",
) -> TabCharge:
    """Porte une addition au compte, au taux du jour. Au-delà de la limite, il faut l'accord d'un
    responsable ou de l'organisateur (10.4). À appeler dans une transaction."""
    booking, plan = _served(booking_id, place_id)
    if plan.limit is None:
        raise Refused(
            "Rien ne va au compte de l'organisateur pour cet événement : la personne paie.",
            code="COMPTE_NON_OUVERT",
        )
    target = deposits.contract(booking).currency
    rows = [money.convert_line(line, currency, target) for line in lines]
    total = sum((row["total"] for row in rows), ZERO)
    after = used(booking, target) + total
    over = min(max(after - plan.limit, ZERO), total)
    agreed_name = common.text(agreed_name)[:150]
    if over and not approved_by_id and not agreed_name:
        raise Refused(
            f"La limite de l'événement est de {money.quantize(plan.limit, target)} {target} :"
            f" elle serait dépassée de {money.quantize(over, target)} {target}."
            " Demandez l'accord d'un responsable ou de l'organisateur.",
            code="LIMITE_ATTEINTE",
        )
    row = TabCharge.objects.create(
        booking=booking,
        bill_ref=bill_ref,
        order_number=order_number,
        outlet=outlet,
        on_date=on_date,
        currency=target,
        total_ht=sum((row["total_ht"] for row in rows), ZERO),
        total=total,
        lines=[_kept(row) for row in rows],
        over=over,
        approved_by_id=approved_by_id if over else None,
        agreed_name=agreed_name if over else "",
        created_by_id=user_id,
    )
    audit.record(
        "event.tab_charged",
        booking,
        after={
            "order": order_number,
            "outlet": outlet,
            "total": str(total),
            "currency": target,
            "over": str(over),
            "agreed_by": ("responsable" if approved_by_id else "organisateur") if over else None,
        },
    )
    common.changed()
    return row


def _kept(line) -> dict:
    return {
        "label": line["label"],
        "family": line["family"],
        "cost": None if line["cost"] is None else str(line["cost"]),
        **{
            key: str(line[key])
            for key in ("quantity", "unit_ht", "total_ht", "total", "discount_ht")
        },
        "taxes": [
            {**tax, "rate": str(tax["rate"]), "amount": str(tax["amount"])} for tax in line["taxes"]
        ],
    }


def cancel(bill_ref, *, user_id, reason) -> None:
    """L'addition redevient à payer, tant que l'événement n'est pas facturé (RG-EXE-06)."""
    found = TabCharge.objects.get(bill_ref=bill_ref)
    booking = common.locked(Booking, found.booking_id)
    if booking.status not in SOLD:
        raise Refused(
            "L'événement est déjà facturé : sa facture se corrige par un avoir.",
            code="EVENEMENT_FACTURE",
        )
    found.cancelled_at, found.cancelled_by_id = timezone.now(), user_id
    found.cancel_reason = reason[:200]
    found.save()
    audit.record(
        "event.tab_cancelled",
        booking,
        before={"order": found.order_number, "total": str(found.total)},
        after={"reason": found.cancel_reason},
    )
    common.changed()


def take(booking_id, place_id, counts) -> dict:
    """Unités servies dans le forfait : {article: quantité}. Au-delà du prévu, elles se paient."""
    booking, plan = _served(booking_id, place_id)
    for item_ref, count in counts.items():
        item = plan.items.filter(item_ref=item_ref).first()
        if item is None:
            raise Refused(
                "Un de ces articles n'est pas compris dans le forfait.", code="ARTICLE_NON_COMPRIS"
            )
        left = max(planned(item, booking) - item.used, 0)
        if count > left:
            raise Refused(
                f"{item.item_name} : il en reste {left} dans le forfait.", code="FORFAIT_EPUISE"
            )
        item.used += count
        item.save(update_fields=["used", "updated_at"])
    common.changed()
    return {"number": booking.number, "title": booking.title}


def give_back(booking_id, counts) -> None:
    """La ligne n'est finalement pas comprise."""
    booking = common.locked(Booking, booking_id)
    for item_ref, count in counts.items():
        for item in TabItem.objects.filter(plan__booking=booking, item_ref=item_ref):
            item.used = max(item.used - count, 0)
            item.save(update_fields=["used", "updated_at"])
    common.changed()


# Compte et facture (10.5).


def charges(booking) -> list[TabCharge]:
    return list(booking.tab_charges.filter(cancelled_at=None).order_by("on_date", "created_at"))


def priced_lines(rows, currency) -> list[dict]:
    """Lignes de la facture : les mêmes articles au même prix se lisent ensemble. Prix et taxes
    restent ceux de l'addition que le client a eue sous les yeux."""
    found = {}
    for charge_ in rows:
        for raw in charge_.lines:
            line = {**raw, "quantity": Decimal(raw["quantity"])}
            for key in ("unit_ht", "total_ht", "total", "discount_ht"):
                line[key] = Decimal(raw[key])
            line = money.convert_line(line, charge_.currency, currency)
            taxes = tuple((t["code"], str(t["rate"])) for t in line["taxes"])
            key = (charge_.outlet, line["label"], line["family"], line["unit_ht"], taxes)
            if key not in found:
                found[key] = {
                    "label": f"{line['label'][: 197 - len(charge_.outlet)]} ({charge_.outlet})",
                    "family": line["family"],
                    "unit_price": line["unit_ht"],
                    "quantity": ZERO,
                    "total_ht": ZERO,
                    "total": ZERO,
                    "discount": ZERO,
                    "taxes": [{**tax, "amount": ZERO} for tax in line["taxes"]],
                }
            row = found[key]
            row["quantity"] += line["quantity"]
            row["total_ht"] += line["total_ht"]
            row["total"] += line["total"]
            row["discount"] += line["discount_ht"]
            for tax, added in zip(row["taxes"], line["taxes"], strict=True):
                tax["amount"] += Decimal(added["amount"])
    return list(found.values())


def refuse_open(booking) -> None:
    """RG-EXE-05."""
    waiting = open_orders(booking)
    if waiting:
        shown = ", ".join(f"{row['outlet']} n° {row['number']}" for row in waiting[:5])
        raise Refused(
            f"Une addition de l'événement est encore ouverte au point de vente : {shown}.",
            code="ADDITION_OUVERTE",
        )


def refuse_used(booking) -> None:
    """Un événement où l'on a déjà consommé ne s'annule pas : il se termine et se facture."""
    refuse_open(booking)
    if charges(booking) or TabItem.objects.filter(plan__booking=booking, used__gt=0).exists():
        raise Refused(
            "Des consommations sont déjà rattachées : terminez l'événement et facturez-les, ou"
            " annulez-les au point de vente.",
            code="ADDITION_RATTACHEE",
        )


def forget(customer) -> None:
    TabCharge.objects.filter(booking__customer=customer).exclude(agreed_name="").update(
        agreed_name="(effacé)"
    )
