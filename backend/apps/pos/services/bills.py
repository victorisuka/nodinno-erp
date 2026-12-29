"""Additions : partage, encaissement, facture au nom du client, remboursement (section 6).

Le module répartit et vérifie ; la facture, le paiement et l'avoir sont ceux du Socle (V4). Une
part se règle dans une seule transaction : facture, encaissements et affectation, ou rien.
"""

from decimal import ROUND_DOWN, Decimal

from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.services import audit, domain_events, events, files, outgoing
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import ApprovalRequest, Customer, Invoice, Payment, PaymentMethod
from apps.socle.services import cash, credit, customers, invoices, languages, money, payments

from ..models import Bill, BillLine, BillRefund, BillSending, LineDiscount, Order, OrderLine
from . import orders
from .clock import now, today

ORIGIN = "pos_bill"
STEP = Decimal("0.0001")
ZERO = Decimal(0)
MAX_PARTS = 50
Status, Kind = Bill.Status, PaymentMethod.Kind
# Hors de la commande : une note périmée, une imputation annulée et remplacée.
VOID = [Status.CANCELLED, Status.ROOM_REVERSED]
# Le paiement s'est fait sur l'appareil de la banque ou de l'opérateur (6.4).
WITH_REFERENCE = {Kind.CARD, Kind.MOBILE_MONEY}


def bills():
    return Bill.objects.select_related(
        "order__outlet", "order__table", "invoice__customer", "customer", "session__register"
    )


def of(order) -> list[Bill]:
    """Parts en vigueur de la commande, numérotées dans l'ordre."""
    rows = list(
        bills()
        .filter(order=order)
        .exclude(status__in=VOID)
        .prefetch_related("lines", "room_charges", "event_charges")
        .order_by("part")
    )
    for rank, bill in enumerate(rows, start=1):
        bill.rank = rank
    return rows


def pays_first(order) -> bool:
    return order.mode == Order.Mode.COUNTER and order.outlet.pay_first


def refuse_unsent(order) -> None:
    waiting = order.lines.filter(status=OrderLine.Status.ENTERED).exists()
    if waiting and not pays_first(order):
        raise Refused(  # RG-ADD-04.
            "Des lignes ne sont pas envoyées : envoyez-les ou retirez-les.",
            code="LIGNES_NON_ENVOYEES",
        )


# Partage (6.2).


def _details(row) -> list[str]:
    """Ce que la note et la facture disent de plus que le nom de l'article."""
    found = [option.name for option in row["options"]]
    if row["line"].menu_id:
        found.insert(0, row["line"].menu.name)
    if row["less"]:
        percent = row["discount"].percent
        found.append(f"remise {percent_text(percent)}" if percent else "remise")
    return found


def percent_text(value) -> str:
    return f"{Decimal(value).normalize():f} %".replace(".", ",")


def unsettled(order) -> list[dict]:
    """Ce qui reste à payer de chaque ligne : ni réglé, ni compris dans un séjour."""
    done = {}
    rows = BillLine.objects.filter(bill__order=order, bill__status=Status.SETTLED)
    for row in rows:
        seen = done.setdefault(row.line_id, {"quantity": ZERO, "total": ZERO, "taxes": {}})
        seen["quantity"] += row.quantity
        # Avant la remise de cette part : elle ne se reporte pas sur ce qui reste.
        seen["total"] += row.total + row.discount
        for tax in row.taxes:
            seen["taxes"][tax["code"]] = seen["taxes"].get(tax["code"], ZERO) + Decimal(
                tax.get("full", tax["amount"])
            )
    result = []
    for row in orders.priced(order):
        line = row["line"]
        past = done.get(line.pk, {"quantity": ZERO, "total": ZERO, "taxes": {}})
        quantity = Decimal(row["payable"]) - past["quantity"]
        if quantity <= 0:
            continue
        names = ", ".join(_details(row))
        result.append(
            {
                "line": line,
                "label": f"{line.name} ({names})" if names else line.name,
                "quantity": quantity,
                "total": max(row["total"] - past["total"], ZERO),
                "unit_ht": (row["full_ht"] / row["payable"]).quantize(STEP),
                "full": row["full_total"] / row["payable"],
                "reduced": bool(row["less"]),
                "taxes": [
                    {**tax, "amount": max(tax["amount"] - past["taxes"].get(tax["code"], 0), ZERO)}
                    for tax in row["taxes"]
                ],
            }
        )
    return result


def _equally(quantity, count) -> list[Decimal]:
    share = (quantity / count).quantize(STEP, rounding=ROUND_DOWN)
    return [*[share] * (count - 1), quantity - share * (count - 1)]


def _by_guest(order, rest):
    """Chacun paie ses lignes ; les lignes communes se répartissent à parts égales."""
    own = {row["line"].guest for row in rest if row["line"].guest}
    paid = set(
        order.bills.filter(status=Status.SETTLED, guest__isnull=False).values_list(
            "guest", flat=True
        )
    )
    everyone = set(range(1, (order.covers or 0) + 1)) | own
    guests = sorted((everyone - paid) | own) or sorted(everyone)
    if not guests:
        raise Refused(
            "Indiquez les convives sur les lignes, ou partagez autrement.", code="CONVIVE_INCONNU"
        )
    parts = {guest: {} for guest in guests}
    for row in rest:
        if row["line"].guest:
            parts[row["line"].guest][row["line"].pk] = row["quantity"]
        else:
            shares = _equally(row["quantity"], len(guests))
            for guest, share in zip(guests, shares, strict=True):
                parts[guest][row["line"].pk] = share
    return [(guest, part) for guest, part in parts.items() if part]


def _by_item(rest, chosen):
    """Parts composées à l'écran ; ce que personne n'a pris forme la dernière."""
    left = {str(row["line"].pk): row for row in rest}
    remaining = {pk: row["quantity"] for pk, row in left.items()}
    parts = []
    for items in chosen:
        part = {}
        for item in items:
            pk, quantity = str(item["line_id"]), Decimal(item["quantity"])
            if pk not in left:
                raise Refused("Ligne inconnue ou déjà réglée.", code="LIGNE_REGLEE")
            if quantity <= 0 or quantity > remaining[pk]:
                raise Refused(  # RG-ADD-03.
                    f"« {left[pk]['label']} » : il ne reste que "
                    f"{remaining[pk].normalize():f} à partager.",
                    code="QUANTITE_INVALIDE",
                )
            remaining[pk] -= quantity
            part[left[pk]["line"].pk] = part.get(left[pk]["line"].pk, ZERO) + quantity
        if part:
            parts.append((None, part))
    others = {left[pk]["line"].pk: quantity for pk, quantity in remaining.items() if quantity > 0}
    return [*parts, (None, others)] if others else parts


def _plan(order, rest, mode, count, parts):
    if mode == "convive":
        return _by_guest(order, rest)
    if mode == "article":
        return _by_item(rest, parts or [])
    count = 1 if mode == "complete" else (count or 0)
    if not 1 <= count <= MAX_PARTS:
        raise Refused(f"De 1 à {MAX_PARTS} parts.", code="PARTAGE_INVALIDE")
    shares = {row["line"].pk: _equally(row["quantity"], count) for row in rest}
    return [(None, {pk: found[i] for pk, found in shares.items()}) for i in range(count)]


def _hidden(row, quantity, total_ht, currency) -> Decimal:
    """Remise hors taxe : ce qui sépare quantité × prix du total. Zéro sans remise."""
    if not row["reduced"]:
        return ZERO
    return max(money.quantize(row["unit_ht"] * quantity, currency) - total_ht, ZERO)


def _spread(row, wanted, carries, currency) -> list[dict | None]:
    """Répartit une ligne entre les parts : la somme est exacte, au centime près.

    L'arrondi d'une part se reporte sur sa ligne suivante : son total ne s'écarte pas du partage
    exact, et l'écart final va à la dernière part (RG-ADD-02).
    """
    result, takers = [None] * len(wanted), [i for i, q in enumerate(wanted) if q]
    left, given = row["total"], ZERO
    for i in takers:
        exact = row["total"] * wanted[i] / row["quantity"] + carries[i]
        amount = left if i == takers[-1] else min(max(money.quantize(exact, currency), ZERO), left)
        carries[i] = exact - amount
        before, given, left = given, given + amount, left - amount

        def until(tax, reached):
            if not row["total"]:
                return ZERO
            return money.quantize(tax["amount"] * reached / row["total"], currency)

        shares = [until(tax, given) - until(tax, before) for tax in row["taxes"]]
        result[i] = {
            "quantity": wanted[i],
            "total": amount,
            "total_ht": amount - sum(shares, ZERO),
            "discount_ht": _hidden(row, wanted[i], amount - sum(shares, ZERO), currency),
            "taxes": [
                {**tax, "rate": str(tax["rate"]), "amount": str(share)}
                for tax, share in zip(row["taxes"], shares, strict=True)
            ],
        }
    return result


def next_part(order) -> int:
    return (order.bills.aggregate(n=Max("part"))["n"] or 0) + 1


def create(order_id, *, actor, expected_version, mode, count=None, parts=None) -> Order:
    """Demande l'addition, entière ou partagée. Un nouveau partage remplace celui en attente."""
    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        refuse_unsent(order)
        rest = unsettled(order)
        if not rest:
            raise Refused("Rien à payer sur cette commande.", code="RIEN_A_PAYER")
        plan = _plan(order, rest, mode, count, parts)
        if len(plan) > MAX_PARTS:
            raise Refused(f"De 1 à {MAX_PARTS} parts.", code="PARTAGE_INVALIDE")
        orders.void_bills(order)
        number = next_part(order)
        carries = [ZERO] * len(plan)
        shares = [
            _spread(row, [part.get(row["line"].pk) for _, part in plan], carries, order.currency)
            for row in rest
        ]
        for i, (guest, _) in enumerate(plan):
            mine = [(row, share[i]) for row, share in zip(rest, shares, strict=True) if share[i]]
            write(
                order,
                part=number + i,
                guest=guest,
                created_by_id=actor.user_id,
                lines=[
                    {
                        "line_id": row["line"].pk,
                        "label": row["label"],
                        "unit_ht": row["unit_ht"],
                        **share,
                    }
                    for row, share in mine
                ],
            )
        return orders.changed(order)


LINE_FIELDS = (
    "line_id",
    "label",
    "quantity",
    "unit_ht",
    "total_ht",
    "total",
    "taxes",
    "discount",
    "discount_ht",
    "loyalty",
)
LOYALTY_FIELDS = ("loyalty_ref", "loyalty_points", "loyalty_discount", "customer_id")
DISCOUNT_FIELDS = (
    "discount",
    "discount_percent",
    "discount_reason",
    "discounted_by_id",
    "discount_approved_by_id",
)


def write(order, *, part, guest, created_by_id, lines, **discount) -> Bill:
    """Écrit une part ; ses totaux sont la somme de ses lignes."""
    bill = Bill.objects.create(
        establishment_id=order.establishment_id,
        order=order,
        part=part,
        guest=guest,
        currency=order.currency,
        total_ht=sum((line["total_ht"] for line in lines), ZERO),
        total=sum((line["total"] for line in lines), ZERO),
        created_by_id=created_by_id,
        **discount,
    )
    for position, line in enumerate(lines, start=1):
        BillLine.objects.create(bill=bill, position=position, **line)
    return bill


def copied(bill) -> dict:
    """De quoi réécrire la même part, avec ses remises."""
    return {
        "guest": bill.guest,
        "lines": [
            {field: getattr(line, field) for field in LINE_FIELDS}
            for line in bill.lines.order_by("position")
        ],
        **{field: getattr(bill, field) for field in (*DISCOUNT_FIELDS, *LOYALTY_FIELDS)},
    }


def refuse_loyalty(bill) -> None:
    """Les points servent sur la facture du membre : pas sur une note payée ailleurs."""
    if bill.loyalty_ref:
        raise Refused(
            "Retirez d'abord la remise de fidélité : elle vaut seulement sur une facture faite "
            "ici, au nom du membre.",
            code="REMISE_FIDELITE_PRESENTE",
        )


# Encaissement (6.4).


def _own_session(order, user_id):
    """La recette appartient à qui encaisse : sa session, sur une caisse du lieu (RG-SRV-01)."""
    session = cash.current(order.establishment_id, user_id)
    attached = order.outlet.register_links.values_list("register_id", flat=True)
    if session is None or session.register_id not in attached:
        raise Refused(
            f"Ouvrez votre caisse pour {order.outlet.name}, ou demandez à la personne qui "
            "encaisse.",
            code="CAISSE_FERMEE",
        )
    return session


def locked_bill(bill_id, actor) -> Bill:
    """La commande d'abord, comme partout ; elle peut être fermée."""
    order_id = Bill.objects.values_list("order_id", flat=True).get(pk=bill_id)
    order = Order.objects.select_for_update().get(pk=order_id)
    orders._allow(order, actor)
    bill = Bill.objects.select_for_update().get(pk=bill_id)
    bill.order = order
    return bill


def methods(establishment_id, currency) -> list[dict]:
    """Moyens utilisables ici, avec le taux vers la devise de la commande."""
    rows = PaymentMethod.objects.filter(
        establishment_id=establishment_id, active=True, needs_validation=False
    ).order_by("kind", "name")
    result = []
    for method in rows:
        try:
            rate = money.rate(method.currency, currency)
        except Refused:
            continue  # Aucun taux saisi : ce moyen ne sert pas encore.
        result.append({"method": method, "rate": rate})
    return result


def collection(bill_id, actor) -> dict:
    """De quoi encaisser : moyens, dû dans chaque devise, caisse de la personne."""
    bill = bills().get(pk=bill_id)
    orders._allow(bill.order, actor)
    try:
        session = _own_session(bill.order, actor.user_id)
    except Refused:
        session = None
    return {
        "methods": [
            {
                "id": row["method"].pk,
                "name": row["method"].name,
                "kind": row["method"].kind,
                "currency": row["method"].currency,
                "rate": row["rate"],
                "due": money.quantize(bill.total / row["rate"], row["method"].currency),
                "decimals": money.currency(row["method"].currency).decimals,
                "needs_reference": row["method"].kind in WITH_REFERENCE,
                "needs_comment": row["method"].comment_required,
            }
            for row in methods(bill.establishment_id, bill.currency)
        ],
        "register_name": session.register.name if session else None,
        "change_currencies": session.register.currencies if session else [],
    }


def find_customers(query) -> list[dict]:
    """Client à facturer. Le client de passage n'est le nom de personne."""
    rows = customers.search(query).filter(walk_in_establishment=None)
    return [
        {
            "id": customer.pk,
            "name": customer.display_name,
            "number": customer.number,
            "on_account": customers.credit_limit(customer) is not None,
        }
        for customer in rows.order_by("search_text")[:20]
    ]


def _pay(bill, invoice, customer_id, position, row) -> None:
    method = PaymentMethod.objects.filter(
        pk=row["method_id"], establishment_id=bill.establishment_id, active=True
    ).first()
    if method is None:
        raise Refused("Moyen de paiement inconnu ou inactif.", code="MOYEN_INCONNU")
    reference = (row.get("reference") or "").strip()
    if method.kind in WITH_REFERENCE and not reference:
        raise Refused(
            f"{method.name} : saisissez la référence du paiement.", code="REFERENCE_OBLIGATOIRE"
        )
    if payments.balance_due(invoice) <= 0:
        raise Refused("Cette part est déjà couverte.", code="MONTANT_TROP_ELEVE")
    amount = row.get("amount")
    if amount is None:  # Tout ce qui reste, arrondi dans la devise du moyen.
        amount = payments.to_settle(invoice, method.currency)
    payment, _ = payments.record(
        establishment_id=bill.establishment_id,
        customer_id=customer_id,
        method_id=method.pk,
        amount=amount,
        idempotency_key=f"{ORIGIN}:{bill.pk}:{position}",
        reference=reference,
        details=row.get("details"),
        comment=row.get("comment") or "",
        origin_type=ORIGIN,
        origin_id=bill.pk,
        allocations=[{"invoice_id": invoice.pk, "amount": None}],
        tendered=row.get("tendered"),
        tip=row.get("tip") or 0,
        change_currency=row.get("change_currency") or None,
    )
    if payments.available(payment) > 0:
        raise Refused(
            f"{method.name} : le montant dépasse ce qui reste à payer.", code="MONTANT_TROP_ELEVE"
        )
    invoice.refresh_from_db()


def _leave_due(bill, customer, rest, reason, actor) -> None:
    """Le reste n'est pas payé : compte société dans son plafond, ou décision d'un responsable."""
    if reason:
        if not actor.may_refund:
            raise PermissionRefused("Seul un responsable clôt une addition non payée.")
        return
    # Verrouillée : deux additions au même moment ne dépassent pas ensemble le plafond.
    customer = Customer.objects.select_for_update().get(pk=customer.pk)
    state = credit.situation(customer)
    if state is None:
        raise Refused("Ce client n'a pas de compte à crédit.", code="COMPTE_CREDIT_ABSENT")
    # La facture vient d'être émise : son reste à payer est déjà dans l'encours.
    if state["exceeded"]:
        raise Refused(
            f"Plafond de crédit atteint pour {customer.display_name} : il reste "
            f"{max(state['available'] + _in(state['currency'], rest, bill), ZERO)} "
            f"{state['currency']}.",
            code="PLAFOND_ATTEINT",
        )


def _in(currency, amount, bill) -> Decimal:
    if currency == bill.currency:
        return money.quantize(amount, currency)
    return money.convert(amount, bill.currency, currency)["amount"]


def _invoice(bill, customer, reference="") -> Invoice:
    draft = invoices.create_from_lines(
        establishment_id=bill.establishment_id,
        customer_id=customer.pk,
        currency=bill.currency,
        lines=[
            {
                "label": line.label[:200],
                "quantity": line.quantity,
                "unit_price": line.unit_ht,
                "family": line.line.sales_family,
                "total_ht": line.total_ht,
                "total": line.total,
                "discount_amount": line.discount_ht,
                "loyalty_amount": line.loyalty,
                "taxes": line.taxes,
            }
            for line in bill.lines.select_related("line").order_by("position")
        ],
        origin_type=ORIGIN,
        origin_id=bill.pk,
        receipt_reference=reference,
        sales_point=bill.order.outlet.name,
        loyalty_ref=bill.loyalty_ref,
    )
    return invoices.issue(draft.pk, held=None)


def already_settled(bill, key) -> bool:
    """Vrai si ce même envoi a déjà réglé la part (RG-ADD-07) ; refuse si un autre l'a fait."""
    if bill.status == Status.SETTLED:
        if bill.idempotency_key == key:
            return True
        raise Refused("Cette part est déjà réglée.", code="ADDITION_DEJA_REGLEE")
    if bill.status in VOID:
        raise VersionConflict  # La commande a changé : l'écran relit la nouvelle addition.
    return False


def mark_settled(bill, *, session, actor, key) -> None:
    bill.status, bill.session = Status.SETTLED, session
    bill.business_date = today(bill.establishment_id)
    bill.settled_by_id, bill.settled_at = actor.user_id, now()
    bill.idempotency_key = key
    bill.save()


def after_settlement(order, actor) -> None:
    """Dernière part réglée : le comptoir envoie en préparation, la commande se clôt."""
    from . import preparation

    if not unsettled(order):
        if pays_first(order):
            preparation.send_paid(order, actor)
        close_if_settled(order)
    orders.changed(order)


def settle(
    bill_id,
    *,
    actor,
    key,
    payments_=(),
    customer_id=None,
    on_account=False,
    reason="",
    approver_id=None,
    reference="",
) -> Bill:
    """Règle une part. Le même envoi reçu deux fois ne règle qu'une fois (RG-ADD-07).

    `reference` : reçu provisoire remis hors ligne, repris sur la facture (9.2).
    """
    from . import preparation

    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    reason = (reason or "").strip()
    with transaction.atomic():
        bill = locked_bill(bill_id, actor)
        order = bill.order
        if already_settled(bill, key):
            return bills().get(pk=bill.pk)
        refuse_unsent(order)
        # Verrouillée : sa clôture, et le rapport figé ensuite, attendent cette addition.
        session = orders.held_open(_own_session(order, actor.user_id))
        invoice = customer = None
        rest = ZERO
        if bill.total == 0:
            # Rien à facturer : un motif et l'accord d'un responsable (14.3).
            if payments_:
                raise Refused("Cette part est à zéro.", code="MONTANT_TROP_ELEVE")
            reason = reason or bill.discount_reason
            if not reason:
                raise Refused("Indiquez pourquoi rien n'est à payer.", code="MOTIF_OBLIGATOIRE")
            # Une remise de tout le total a déjà reçu son accord.
            if not bill.discount and not actor.may_cancel and approver_id is None:
                raise preparation.ApprovalRequired(
                    "L'accord d'un responsable est nécessaire pour une addition à zéro."
                )
        else:
            walk_in = customers.walk_in(bill.establishment_id)
            named = customer_id or bill.customer_id  # Le membre qui utilise ses points.
            customer = customers.resolve(named) if named else walk_in
            invoice = _invoice(bill, customer, reference)
            for position, row in enumerate(payments_, start=1):
                _pay(bill, invoice, customer.pk, position, row)
            rest = payments.balance_due(invoice)
            if rest > 0:
                if not on_account and not reason:
                    raise Refused(f"Il reste {rest} {bill.currency} à payer.", code="RESTE_A_PAYER")
                _leave_due(bill, customer, rest, reason, actor)
        bill.invoice, bill.customer = invoice, customer
        bill.left_due = rest > 0
        bill.reason = reason if rest > 0 or bill.total == 0 else ""
        mark_settled(bill, session=session, actor=actor, key=key)
        audit.record(
            "bill.settle",
            bill,
            after={
                "order": order.number,
                "total": str(bill.total),
                "currency": bill.currency,
                "invoice": invoice.number if invoice else None,
                "left_due": str(rest),
                "reason": bill.reason,
                "approved_by": str(approver_id) if approver_id else None,
            },
        )
        domain_events.publish("bill.settled", payload(bill), producer="pos")
        after_settlement(order, actor)
        return bills().get(pk=bill.pk)


def payload(bill) -> dict:
    return {
        "bill_id": str(bill.pk),
        "order_id": str(bill.order_id),
        "invoice_id": str(bill.invoice_id) if bill.invoice_id else None,
        "establishment_id": str(bill.establishment_id),
        "currency": bill.currency,
        "total": str(bill.total),
        "discount": str(bill.discount),
        "items": [
            {
                "menu_item_id": str(row.line.item_id),
                "order_line_id": str(row.line_id),
                "quantity": str(row.quantity),
                "total_ht": str(row.total_ht),
            }
            for row in bill.lines.select_related("line").order_by("position")
        ],
    }


def close_if_settled(order) -> None:
    """Toutes les parts réglées : la commande se clôt et la table se libère. À enregistrer après."""
    if unsettled(order) or not order.bills.filter(status=Status.SETTLED).exists():
        return
    close(order)


def close(order) -> None:
    order.status, order.closed_at = Order.Status.CLOSED, now()
    audit.record("order.close", order, after={"number": order.number})
    offered = LineDiscount.objects.filter(
        line__order=order, kind=LineDiscount.Kind.OFFERED, withdrawn_at=None
    )
    domain_events.publish(
        "order.closed",
        {
            "order_id": str(order.pk),
            "establishment_id": str(order.establishment_id),
            # Consommés sans être vendus : aucune addition ne les porte (6.3).
            "offered": [
                {
                    "menu_item_id": str(row.line.item_id),
                    "order_line_id": str(row.line_id),
                    "quantity": row.quantity,
                }
                for row in offered.select_related("line").order_by("created_at")
            ],
        },
        producer="pos",
    )


def finish(order_id, *, actor, expected_version) -> Order:
    """Clôt une commande où tout est offert ou compris : il n'y a rien à encaisser (14.3).

    Chaque offert porte déjà son motif et son accord.
    """
    from . import preparation

    with transaction.atomic():
        order = orders.locked(order_id, actor, expected_version)
        refuse_unsent(order)
        rows = orders.priced(order)
        if unsettled(order) or not any(
            row["included"] or orders.offered_quantity(row["discount"]) for row in rows
        ):
            raise Refused("Il reste quelque chose à payer.", code="RESTE_A_PAYER")
        if pays_first(order):
            preparation.send_paid(order, actor)
        close(order)
        return orders.changed(order)


# Après l'encaissement (6.5 et 6.7).


def _settled(bill_id, actor) -> Bill:
    bill = locked_bill(bill_id, actor)
    if bill.charged_to_room:
        raise Refused(
            "Cette addition est sur la chambre du client : aucune facture n'est faite ici.",
            code="ADDITION_SUR_CHAMBRE",
        )
    if bill.charged_to_event:
        raise Refused(
            "Cette addition est au compte d'un événement : sa facture finale la reprendra.",
            code="ADDITION_SUR_EVENEMENT",
        )
    if bill.status != Status.SETTLED or bill.invoice_id is None:
        raise Refused("Cette addition n'a pas de facture.", code="ADDITION_NON_REGLEE")
    return bill


def reissue(bill_id, *, actor, customer_id) -> Bill:
    """Facture demandée après coup : avoir total, puis facture au nom du client (6.5)."""
    with transaction.atomic():
        bill = _settled(bill_id, actor)
        customer = customers.resolve(customer_id)
        before = bill.invoice.number
        bill.invoice = invoices.reissue(
            bill.invoice_id,
            customer_id=customer.pk,
            reason=f"Facture établie au nom de {customer.display_name}",
        )
        bill.customer, bill.ticket_printed_at = customer, None
        bill.save(update_fields=["invoice", "customer", "ticket_printed_at"])
        audit.record(
            "bill.reissue_invoice",
            bill,
            before={"invoice": before},
            after={"invoice": bill.invoice.number, "customer": customer.number},
        )
        events.emit("order.changed")
        return bills().get(pk=bill.pk)


def refund(
    bill_id, *, actor, key, reason, lines=None, give_back=True, restock=False
) -> tuple[BillRefund, bool]:
    """Avoir sur les lignes choisies, puis argent rendu par le moyen d'origine (RG-ADD-08).

    `lines` : [{"line_id": ligne d'addition, "quantity"}] ; sans liste, tout ce qui reste.
    Renvoie aussi si un second responsable doit encore approuver la sortie d'argent.
    """
    if not key:
        raise Refused("En-tête Idempotency-Key obligatoire.", code="CLE_OBLIGATOIRE")
    with transaction.atomic():
        bill = _settled(bill_id, actor)
        existing = BillRefund.objects.filter(idempotency_key=key).first()
        if existing:
            if existing.bill_id != bill.pk:
                raise Refused("Demande déjà reçue pour une autre addition.", code="DOUBLON")
            return existing, _awaiting(existing)
        chosen = None
        if lines is not None:
            billed = {str(row.pk): row for row in bill.lines.all()}
            invoiced = dict(bill.invoice.lines.values_list("position", "pk"))
            chosen = []
            for row in lines:
                source = billed.get(str(row["line_id"]))
                if source is None:
                    raise Refused("Ligne inconnue sur cette addition.", code="LIGNE_INCONNUE")
                chosen.append(
                    {"line_id": invoiced[source.position], "quantity": row.get("quantity")}
                )
        note = invoices.credit(bill.invoice_id, reason=reason, lines=chosen)
        released = payments.released_by(note)
        if released and not give_back:
            owner = bill.invoice.customer
            if owner.walk_in_establishment_id or any(
                row.payment.customer_id != owner.pk for row in released
            ):
                raise Refused(
                    "Un crédit se garde seulement pour un client nommé avant le paiement : "
                    "rendez l'argent.",
                    code="CREDIT_IMPOSSIBLE",
                )
        done = BillRefund.objects.create(
            bill=bill,
            credit_note=note,
            reason=note.reason,
            given_back=give_back and bool(released),
            restock=restock,
            created_by_id=actor.user_id,
            idempotency_key=key,
            business_date=today(bill.establishment_id),
            session=cash.current(bill.establishment_id, actor.user_id),
        )
        if give_back:
            for row in released:
                payments.refund(
                    row.payment_id,
                    amount=-row.amount,
                    reason=note.reason,
                    idempotency_key=f"{done.pk}:{row.pk}",
                    user_id=actor.user_id,
                )
        audit.record(
            "bill.refund",
            bill,
            after={
                "credit_note": note.number,
                "total": str(note.total),
                "reason": note.reason,
                "given_back": done.given_back,
                "restock": restock,
            },
        )
        numbers = {row.position: row for row in bill.lines.select_related("line")}
        positions = {row.pk: row.position for row in bill.invoice.lines.all()}
        domain_events.publish(
            "bill.refunded",
            {
                "bill_id": str(bill.pk),
                "credit_note_id": str(note.pk),
                "establishment_id": str(bill.establishment_id),
                "restock": restock,
                "items": [
                    {
                        "menu_item_id": str(numbers[positions[row.original_line_id]].line.item_id),
                        "order_line_id": str(numbers[positions[row.original_line_id]].line_id),
                        "quantity": str(row.quantity),
                        "total_ht": str(row.total_ht),
                    }
                    for row in note.lines.order_by("position")
                ],
            },
            producer="pos",
        )
        events.emit("order.changed")
        return done, _awaiting(done)


def _awaiting(done) -> bool:
    keys = [f"{done.pk}:{row.pk}" for row in payments.released_by(done.credit_note)]
    return ApprovalRequest.objects.filter(
        details__idempotency_key__in=keys, status=ApprovalRequest.Status.PENDING
    ).exists()


# Lecture et documents.


def search(establishment_id, actor, *, query="", day=None):
    """E100 : additions réglées, les plus récentes d'abord."""
    done = [Status.SETTLED, Status.ROOM_REVERSED]
    rows = bills().filter(establishment_id=establishment_id, status__in=done)
    if not actor.sees_all:
        rows = rows.filter(Q(order__server_id=actor.user_id) | Q(settled_by_id=actor.user_id))
    query = (query or "").strip()
    if query:
        found = Q(invoice__number__icontains=query)
        found |= Q(customer__in=customers.search(query, include_archived=True))
        found |= Q(room_charges__room__iexact=query)
        found |= Q(event_charges__event_number__icontains=query)
        if query.isdigit():
            found |= Q(order__number=int(query))
        rows = rows.filter(found)
    if day:
        rows = rows.filter(business_date=day)
    rows = rows.prefetch_related("lines", "refunds__credit_note", "room_charges", "event_charges")
    return rows.order_by("-settled_at")[:100]


def readable(bill_id, actor) -> Bill:
    rows = bills().prefetch_related(
        "lines", "refunds__credit_note", "room_charges", "event_charges"
    )
    bill = rows.get(pk=bill_id)
    if bill.settled_by_id != actor.user_id:
        orders._allow(bill.order, actor)
    return bill


def money_in(bill) -> list[dict]:
    """Paiements de la facture en vigueur, avec la monnaie rendue."""
    if bill.invoice_id is None:
        return []
    rows = {}
    for row in bill.invoice.allocations.select_related("payment__method").order_by("created_at"):
        if row.release_of_id is None:
            rows.setdefault(row.payment_id, row.payment)
    return [_paid(payment) for payment in rows.values()]


def _paid(payment: Payment) -> dict:
    change = payment.details.get("change")
    return {
        "method_name": payment.method.name,
        "kind": payment.method.kind,
        "amount": payment.amount,
        "tip": payment.tip,
        "currency": payment.currency,
        "reference": payment.reference,
        "tendered": payment.details.get("tendered"),
        "change": change if change and Decimal(change) else None,
        "change_currency": payment.details.get("change_currency") or "",
    }


def credited(bill) -> dict:
    """Quantité déjà créditée de chaque ligne de l'addition, par position."""
    if bill.invoice_id is None:
        return {}
    result = {}
    for refund_ in bill.refunds.all():
        if refund_.credit_note.original_invoice_id != bill.invoice_id:
            continue
        for row in refund_.credit_note.lines.select_related("original_line"):
            position = row.original_line.position
            result[position] = result.get(position, ZERO) + row.quantity
    return result


def note(bill_id, actor) -> tuple[bytes, str]:
    """Document provisoire, sans numéro officiel (6.1)."""
    from .. import pdf

    bill = readable(bill_id, actor)
    if bill.status != Status.OPEN:
        raise VersionConflict
    parts = of(bill.order)
    rank = next(row.rank for row in parts if row.pk == bill.pk)
    return pdf.render_note(bill, rank, len(parts)), f"Note-{bill.order.number}.pdf"


def ticket(bill_id, actor) -> tuple[bytes, str]:
    """Présentation courte de la facture ; à partir de la deuxième, DUPLICATA (6.5)."""
    from .. import pdf

    readable(bill_id, actor)
    with transaction.atomic():
        bill = Bill.objects.select_for_update().get(pk=bill_id)
        unpaid = bill.charged_to_room or bill.charged_to_event
        if bill.status != Status.SETTLED or not (bill.invoice_id or unpaid):
            raise Refused("Cette addition n'a pas de facture.", code="ADDITION_NON_REGLEE")
        copy = bill.ticket_printed_at is not None
        if copy:
            number = bill.invoice.number if bill.invoice_id else None
            audit.record("bill.duplicate", bill, after={"invoice": number})
        else:
            bill.ticket_printed_at = timezone.now()
            bill.save(update_fields=["ticket_printed_at"])
        if bill.charged_to_room:  # À faire signer ; le folio sera facturé (7.1).
            slip = pdf.render_room_slip(bill, bill.room_charges.get(), duplicate=copy)
            return slip, f"Chambre-{bill.order.number}.pdf"
        if bill.charged_to_event:  # La facture finale de l'événement la reprendra (10.4).
            slip = pdf.render_event_slip(bill, bill.event_charges.get(), duplicate=copy)
            return slip, f"Evenement-{bill.order.number}.pdf"
        content = pdf.render_ticket(bill, money_in(bill), duplicate=copy)
        return content, f"{bill.invoice.number}-ticket.pdf"


def send_invoice(bill_id, *, actor, email="") -> BillSending:
    """Facture du Socle par e-mail, suivie et rejouée en cas de panne."""
    readable(bill_id, actor)
    with transaction.atomic():
        bill = _settled(bill_id, orders.Actor(user_id=actor.user_id, sees_all=True))
        recipient = (email or "").strip() or customers.email_of(bill.customer)
        if not recipient:
            raise Refused("Saisissez l'adresse e-mail du client.", code="EMAIL_OBLIGATOIRE")
        sending = BillSending(bill=bill, invoice=bill.invoice)
        outgoing.queue(sending, recipient)
        sending.save()
        audit.record("bill.send", sending, after={"invoice": bill.invoice.number})
        organisation_id = str(current().organisation_id)

        def later():
            from ..tasks import deliver_invoices

            deliver_invoices.delay(organisation_id=organisation_id)

        transaction.on_commit(later)
    return sending


def _compose(sending):
    invoice = invoices.render_pdf(sending.invoice_id)
    lang, name = invoice.language, invoice.establishment.name
    subject = languages.say(lang, f"{name} : facture", f"{name}: invoice")
    body = languages.say(
        lang,
        f"Bonjour,\n\nVeuillez trouver ci-joint votre facture {invoice.number}.\n\n{name}\n",
        f"Dear customer,\n\nPlease find attached your invoice {invoice.number}.\n\n{name}\n",
    )
    attachment = (f"{invoice.number}.pdf", files.read(invoice.pdf), "application/pdf")
    return f"{subject} {invoice.number}", body, [attachment]


def _delivered(sending) -> None:
    audit.record("bill.send_result", sending, after={"status": sending.status})
    events.emit("order.changed")


def deliver() -> int:
    return outgoing.deliver(BillSending, _compose, _delivered)
