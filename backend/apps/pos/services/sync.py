"""Retour du réseau : ce qu'un terminal a fait hors ligne est rejoué dans l'ordre (section 9).

Rien ne se perd et rien ne compte deux fois : une opération est inscrite avec son résultat. Ce qui
ne peut pas s'appliquer attend un responsable ; ce qui s'applique malgré un écart le lui signale.
La vente est déjà faite et l'argent déjà reçu : le serveur garde le prix et l'heure du terminal.
"""

import datetime
import logging
import uuid
from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from django.db import OperationalError, transaction
from django.db.models import Max, Q
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.core.context import current, tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Membership, User
from apps.core.services import audit, events, notifications, parameters, rights
from apps.socle.models import CashSession, Payment, PaymentMethod
from apps.socle.services import cash, money

from ..models import (
    Bill,
    Option,
    Order,
    OrderLine,
    Outlet,
    RecordStatus,
    SyncOperation,
    Table,
    Terminal,
    TerminalPresence,
)
from ..sync_payloads import read
from . import bills, clock, menu, orders, preparation, set_menus

logger = logging.getLogger(__name__)
Kind, Status = SyncOperation.Kind, SyncOperation.Status
CLOCK_SLACK = datetime.timedelta(minutes=5)
NEEDED = {Kind.SETTLE: "bill.settle"}


def note(kind, detail="") -> dict:
    return {"kind": kind, "detail": str(detail)[:200]}


# Avant la coupure.


def met(terminal, user_id) -> None:
    """Cette personne travaille sur ce terminal : elle pourra y continuer hors ligne."""
    TerminalPresence.objects.update_or_create(
        terminal=terminal, user_id=user_id, defaults={"last_seen_at": timezone.now()}
    )


def prefix(terminal) -> str:
    """Début des références provisoires de ce terminal (RG-HLI-04)."""
    return f"P-{terminal.pk.hex[:4].upper()}"


def drawer(terminal, user_id) -> dict | None:
    """De quoi encaisser des espèces sans réseau ; None si c'est impossible ici (9.1)."""
    establishment_id = terminal.establishment_id
    session = cash.current(establishment_id, user_id)
    attached = terminal.outlet.register_links.values_list("register_id", flat=True)
    if (
        not parameters.get("pos.offline_cash", establishment_id)
        # Hors taxes, seul le serveur sait ajouter la taxe au centime près.
        or not parameters.get("pos.prices_include_tax", establishment_id)
        or session is None
        or session.register_id not in attached
    ):
        return None
    found = bills.methods(establishment_id, session.establishment.main_currency)
    return {
        "session_id": session.pk,
        "register_name": session.register.name,
        "change_currencies": session.register.currencies,
        "methods": [
            {
                "id": row["method"].pk,
                "name": row["method"].name,
                "currency": row["method"].currency,
                "rate": row["rate"],
                "decimals": money.currency(row["method"].currency).decimals,
            }
            for row in found
            if row["method"].kind == PaymentMethod.Kind.CASH
            and not row["method"].comment_required
            and row["method"].currency in session.register.currencies
        ],
    }


# Réception.


def receive(terminal, *, sent_at, operations, remaining) -> list[SyncOperation]:
    """`operations` dans l'ordre de saisie ; `remaining` : ce que l'appareil garde encore."""
    drift = timezone.now() - sent_at
    done, fresh = [], []
    with transaction.atomic():
        # Deux envois du même terminal se suivent : l'ordre de la file est celui de la salle.
        terminal = Terminal.objects.select_for_update().get(pk=terminal.pk)
        ids = [row["operation_id"] for row in operations]
        known = {op.operation_id: op for op in terminal.operations.filter(operation_id__in=ids)}
        rank = terminal.operations.aggregate(n=Max("rank"))["n"] or 0
        for row in operations:
            op = known.get(row["operation_id"])
            if op is None:
                rank += 1
                op = _register(terminal, rank, row, drift)
                known[op.operation_id] = op
                fresh.append(op)
            done.append(op)
        Terminal.objects.filter(pk=terminal.pk).update(pending_operations=remaining)
        count = sum(op.status == Status.BLOCKED or bool(op.notices) for op in fresh)
        if count:
            notifications.notify_holders(
                "sync_conflict.resolve",
                terminal.establishment_id,
                "sync.conflicts",
                terminal=terminal.name,
                count=count,
            )
        if fresh:
            events.emit("order.changed")
    return done


def _register(terminal, rank, row, drift) -> SyncOperation:
    now = timezone.now()
    user_id = row["user_id"]
    presence = TerminalPresence.objects.filter(terminal=terminal, user_id=user_id)
    op = SyncOperation(
        establishment_id=terminal.establishment_id,
        terminal=terminal,
        operation_id=row["operation_id"],
        rank=rank,
        kind=row["kind"],
        payload=row["payload"],
        author_id=user_id if presence.exists() else None,
        # L'horloge de l'appareil peut être fausse : seul compte le temps écoulé depuis la saisie.
        entered_at=min(row["entered_at"] + drift, now),
        received_at=now,
        order_ref=row["order_ref"],
    )
    _apply(op)
    op.save()
    return op


def _apply(op) -> None:
    """Applique l'opération, ou la garde bloquée avec la raison. N'enregistre pas `op`."""
    op.notices, op.refusal_code, op.refusal_message = [], "", ""
    op.order = _find(op) or op.order
    try:
        with transaction.atomic():
            _check(op)
            values = read(op.kind, op.payload)
            session = _session(op, values.pop("session_id", None))
            late = clock.closed_since(op.establishment_id, op.entered_at) or bool(
                session and session.status != CashSession.Status.OPEN
            )
            day = clock.day_of(op.establishment_id)
            if late and session:
                op.notices.append(note("en_retard", f"{day:%d/%m/%Y}"))
            if not late:
                day = min(clock.day_of(op.establishment_id, op.entered_at), day)
            _check_person(op)
            organisation_id = current().organisation_id
            with (
                tenant_context(organisation_id=organisation_id, user_id=op.author_id),
                clock.entered(op.entered_at, day),
            ):
                ACTIONS[op.kind](op, values, session)
        op.status = Status.APPLIED
    except OperationalError:
        raise  # La base ne répond plus : l'appareil renverra tout.
    except ValidationError:
        _block(op, "OPERATION_INVALIDE", "Le terminal a envoyé une opération illisible.")
    except APIException as refusal:
        _block(op, getattr(refusal.detail, "code", refusal.default_code), str(refusal.detail))
    except ObjectDoesNotExist:
        _block(op, "ELEMENT_INCONNU", "Un élément de cette opération n'existe plus.")
    except Exception:
        # Une seule opération imprévue ne doit pas retenir toute la file du terminal.
        logger.exception("Opération hors ligne %s non appliquée", op.operation_id)
        _block(op, "ERREUR_INTERNE", "Cette opération n'a pas pu être enregistrée.")


def _block(op, code, message) -> None:
    op.status, op.notices, op.bill = Status.BLOCKED, [], None
    op.refusal_code, op.refusal_message = str(code)[:60], message[:300]
    op.order = _find(op)  # Une commande ouverte puis annulée avec l'opération n'existe plus.


def _check(op) -> None:
    if op.author_id is None:
        raise Refused(
            "La personne n'a jamais ouvert ce terminal en ligne.", code="PERSONNE_INCONNUE"
        )
    before = SyncOperation.objects.filter(
        terminal=op.terminal, order_ref=op.order_ref, status=Status.BLOCKED, rank__lt=op.rank
    )
    if before.exists():
        raise Refused(
            "Une opération précédente de cette commande attend une décision.",
            code="OPERATION_PRECEDENTE",
        )


def _find(op) -> Order | None:
    """Commande visée ; ses lignes ont pu passer à une autre entre-temps (4.6)."""
    rows = orders.orders().filter(establishment_id=op.establishment_id)
    order = rows.filter(idempotency_key=op.order_ref).first()
    if order is None:
        try:
            order = rows.filter(pk=uuid.UUID(op.order_ref)).first()
        except ValueError:
            return None
    while order and order.merged_into_id:
        order = rows.get(pk=order.merged_into_id)
    return order


def _wanted(op) -> Order:
    if op.order is None:
        raise Refused("Cette commande n'est pas enregistrée.", code="COMMANDE_INCONNUE")
    return op.order


def _session(op, session_id) -> CashSession | None:
    """Session de caisse connue du terminal : ouverte avant la saisie (RG-HLI-01)."""
    if session_id is None:
        return None
    session = (
        CashSession.objects.select_related("register")
        .filter(pk=session_id, establishment_id=op.establishment_id)
        .first()
    )
    if session is None or session.opened_at > op.entered_at + CLOCK_SLACK:
        raise Refused(
            "Aucune caisse n'était ouverte au moment de la saisie.", code="CAISSE_INCONNUE"
        )
    op.session = session
    return session


def _check_person(op) -> None:
    """Compte suspendu ou droit retiré pendant la coupure : l'opération est gardée et signalée."""
    membership = Membership.objects.filter(user_id=op.author_id).first()
    needed = NEEDED.get(op.kind, "order.create")
    if (
        membership is None
        or membership.status != Membership.Status.ACTIVE
        or not User.objects.filter(pk=op.author_id, status=User.Status.ACTIVE).exists()
        or not rights.for_membership(membership.pk).has(needed, op.establishment_id)
    ):
        op.notices.append(
            note("compte_suspendu", orders.names([op.author_id]).get(op.author_id, ""))
        )


def _actor(op) -> orders.Actor:
    """Le terminal n'a laissé agir que sur ses propres commandes et au prix de sa carte."""
    return orders.Actor(user_id=op.author_id, sees_all=True, may_price=True)


# Opérations.


def _open(op, values, session) -> None:
    outlet = Outlet.objects.get(pk=op.terminal.outlet_id)
    table = Table.objects.filter(pk=values["table_id"], outlet=outlet).first()
    if table:
        other = table.orders.filter(status=Order.Status.OPEN).exclude(idempotency_key=op.order_ref)
        if other.exists():
            # Les deux commandes sont gardées ; le responsable peut les fusionner.
            op.notices.append(note("table_occupee", table.number))
        if table.status != RecordStatus.ACTIVE:
            op.notices.append(note("table_archivee", table.number))
    found = list(orders.sessions(outlet))
    chosen = next((s for s in found if s.pk == session.pk), None)
    chosen = chosen or next((s for s in found if s.opened_by_id == op.author_id), None)
    chosen = chosen or next(iter(found), None)
    op.order = orders.open_order(
        establishment_id=op.establishment_id,
        outlet_id=outlet.pk,
        actor=_actor(op),
        key=op.order_ref,
        session_id=chosen.pk if chosen else None,
        share=True,
        **values,
    )


def _dish_notices(op, order, item, quantity) -> menu.SaleState:
    state = menu.SaleState(op.establishment_id, order.outlet_id)
    if item.status != RecordStatus.ACTIVE:
        op.notices.append(note("article_archive", item.name))
    else:
        out, left = state.availability(item)
        entered = order.lines.filter(item=item, status=OrderLine.Status.ENTERED)
        waiting = sum(entered.values_list("quantity", flat=True))
        if out or (left is not None and quantity + waiting > left):
            op.notices.append(note("article_epuise", item.name))
    return state


def _price_notice(op, item, kept, listed, currency) -> None:
    if listed is not None and Decimal(kept) != listed:
        shown = [f"{money.quantize(value, currency)} {currency}" for value in (kept, listed)]
        op.notices.append(note("prix_different", f"{item.name} : {shown[0]} / {shown[1]}"))


def _item(op, item_id):
    item = menu.items().filter(pk=item_id, establishment_id=op.establishment_id).first()
    if item is None:
        raise Refused("Article inconnu.", code="ARTICLE_INCONNU")
    return item


def _option_notices(op, item, options, currency) -> None:
    for option in Option.objects.filter(pk__in=options).order_by("name"):
        _price_notice(op, option, options[str(option.pk)], option.price, currency)


def _line(op, values, _session) -> None:
    order = _wanted(op)
    item = _item(op, values["item_id"])
    if not orders.OrderOperation.objects.filter(operation_id=op.operation_id).exists():
        state = _dish_notices(op, order, item, values["quantity"])
        # Un prix libre n'est pas celui de la carte.
        listed = None if item.open_price else state.price(item)
        _price_notice(op, item, values["unit_price"], listed, order.currency)
        _option_notices(op, item, values["options"], order.currency)
    kept = {"unit_price": values.pop("unit_price"), "options": values.pop("options")}
    op.order = orders.add_line(
        order.pk, actor=_actor(op), operation_id=op.operation_id, kept=kept, **values
    )


def _menu(op, values, _session) -> None:
    order = _wanted(op)
    item = _item(op, values["item_id"])
    if not orders.OrderOperation.objects.filter(operation_id=op.operation_id).exists():
        state = _dish_notices(op, order, item, values["quantity"])
        _price_notice(op, item, values["price"], state.price(item), order.currency)
        for choice in values["choices"]:
            dish = _item(op, choice["item_id"])
            _dish_notices(op, order, dish, values["quantity"])
            _option_notices(op, dish, choice["options"], order.currency)
    op.order = set_menus.add(
        order.pk,
        actor=_actor(op),
        operation_id=op.operation_id,
        kept=values.pop("price"),
        **values,
    )


def _send(op, values, _session) -> None:
    order = _wanted(op)
    waiting = order.lines.filter(status=OrderLine.Status.ENTERED)
    if order.status == Order.Status.OPEN and not waiting.exists():
        return  # Déjà parti : un envoi en ligne resté sans réponse, ou un autre terminal.
    op.order = preparation.send(
        order.pk,
        actor=_actor(op),
        operation_id=op.operation_id,
        expected_version=order.version,
        courses=values["courses"],
    )


def _settle(op, values, session) -> None:
    order = _wanted(op)
    key = values["key"] or str(op.operation_id)
    if session.opened_by_id != op.author_id:
        raise Refused("Cette caisse est tenue par une autre personne.", code="CAISSE_INCONNUE")
    done = Bill.objects.filter(order=order, idempotency_key=key, status=Bill.Status.SETTLED).first()
    if done:
        op.bill = done  # Encaissé en ligne juste avant la coupure : une seule fois (14.3).
        return
    method = PaymentMethod.objects.get(pk=values["method_id"], establishment_id=op.establishment_id)
    if method.kind != PaymentMethod.Kind.CASH:
        raise Refused("Hors ligne, seules les espèces s'encaissent.", code="MOYEN_INTERDIT")
    if not parameters.get("pos.offline_cash", op.establishment_id):
        op.notices.append(note("encaissement_interdit"))
    actor = _actor(op)
    waiting = [bill for bill in bills.of(order) if bill.status == Bill.Status.OPEN]
    if len(waiting) != 1 or waiting[0].total != values["total"]:
        order = bills.create(order.pk, actor=actor, expected_version=order.version, mode="complete")
        waiting = [bill for bill in bills.of(order) if bill.status == Bill.Status.OPEN]
    bill = waiting[0]
    if bill.total != values["total"]:
        raise Refused(
            f"Reçu {money.quantize(values['total'], bill.currency)} {bill.currency}, mais "
            f"l'addition est de {money.quantize(bill.total, bill.currency)} {bill.currency}.",
            code="MONTANT_DIFFERENT",
        )
    tendered, tip = values["tendered"], values["tip"]
    row = {"method_id": method.pk, "tip": tip}
    if tendered is not None and tendered != values["amount"] + tip:
        row |= {"tendered": tendered, "change_currency": values["change_currency"] or None}
    op.bill = bills.settle(
        bill.pk, actor=actor, key=key, payments_=[row], reference=values["reference"]
    )
    paid = Payment.objects.get(origin_type=bills.ORIGIN, origin_id=str(bill.pk)).amount
    unit = Decimal(1).scaleb(-money.currency(method.currency).decimals)
    if abs(paid - values["amount"]) > unit:
        raise Refused(
            f"Le taux de change a changé : reçu {money.quantize(values['amount'], method.currency)}"
            f" {method.currency}, attendu {money.quantize(paid, method.currency)}.",
            code="TAUX_MODIFIE",
        )
    if order.mode == Order.Mode.TABLE:
        preparation.serve_offline(order)
    op.order = orders.orders().get(pk=order.pk)


ACTIONS = {
    Kind.OPEN: _open,
    Kind.LINE: _line,
    Kind.MENU: _menu,
    Kind.SEND: _send,
    Kind.SETTLE: _settle,
}


# Conflits (E106).


def operations():
    return SyncOperation.objects.select_related(
        "terminal", "order__table", "order__outlet", "bill__invoice"
    )


def conflicts(establishment_id):
    waiting = Q(status=Status.BLOCKED) | Q(resolved_at=None) & ~Q(notices=[])
    return (
        operations()
        .filter(waiting, establishment_id=establishment_id)
        .order_by("received_at", "rank")
    )


def resolve(operation_id, *, user_id, action, reason="") -> SyncOperation:
    """`acquitter` les avis de la commande, `rejouer` ce qui la bloque, `ecarter` avec motif."""
    reason = (reason or "").strip()
    with transaction.atomic():
        terminal_id = SyncOperation.objects.values_list("terminal_id", flat=True).get(
            pk=operation_id
        )
        Terminal.objects.select_for_update().get(pk=terminal_id)
        op = operations().get(pk=operation_id)
        blocked = op.status == Status.BLOCKED
        if blocked == (action == "acquitter") or op.resolved_at:
            raise Refused("Ce conflit est déjà traité.", code="CONFLIT_TRAITE")
        if action == "rejouer":
            _replay(op)
        elif action == "ecarter":
            if not reason:
                raise Refused(
                    "Indiquez pourquoi l'opération est écartée.", code="MOTIF_OBLIGATOIRE"
                )
            op.status = Status.DISCARDED
        if op.status != Status.BLOCKED and not (action == "rejouer" and op.notices):
            op.resolved_at, op.resolved_by_id = timezone.now(), user_id
            op.resolution_reason = reason
        op.save()
        if action == "acquitter":
            SyncOperation.objects.filter(
                terminal=op.terminal,
                order_ref=op.order_ref,
                status=Status.APPLIED,
                resolved_at=None,
            ).exclude(notices=[]).update(resolved_at=op.resolved_at, resolved_by_id=user_id)
        audit.record(
            "sync_operation.resolve",
            op,
            before={"status": Status.BLOCKED if blocked else Status.APPLIED},
            after={"action": action, "status": op.status, "kind": op.kind, "reason": reason},
        )
        events.emit("order.changed")
    return operations().get(pk=op.pk)


def _replay(op) -> None:
    """Dans l'ordre, tout ce qui bloque la même commande ; s'arrête au premier refus."""
    rows = operations().filter(terminal=op.terminal, order_ref=op.order_ref, status=Status.BLOCKED)
    for row in rows.order_by("rank"):
        target = op if row.pk == op.pk else row
        _apply(target)
        target.save()
        if target.status == Status.BLOCKED:
            if target is not op:
                op.refresh_from_db()
            return


# Clôture de caisse et retrait d'un terminal.


def check_closing(session) -> None:
    """RG-SRV-05 : la caisse attend ce que ses terminaux ont encore à envoyer."""
    waiting = Terminal.objects.filter(
        outlet__register_links__register_id=session.register_id,
        pending_operations__gt=0,
        status=Terminal.Status.ACTIVE,
    ).distinct()
    if waiting:
        names = ", ".join(sorted(row.name for row in waiting))
        raise Refused(
            f"Des opérations hors ligne ne sont pas encore reçues : {names}.",
            code="SYNCHRONISATION_REQUISE",
        )
    blocked = SyncOperation.objects.filter(
        Q(session=session) | Q(order__session=session), status=Status.BLOCKED
    ).count()
    if blocked:
        raise Refused(
            f"{blocked} opération(s) hors ligne attendent la décision d'un responsable.",
            code="SYNCHRONISATION_REQUISE",
        )


def unsettled(terminal) -> int:
    """Ce que le retrait du terminal ferait perdre ou laisserait sans décision (RG-HLI-06)."""
    return terminal.pending_operations + terminal.operations.filter(status=Status.BLOCKED).count()


def summary(op) -> str:
    """L'opération en une ligne, pour qui doit décider."""
    payload = op.payload
    if op.kind == Kind.SETTLE:
        method = PaymentMethod.objects.filter(pk=_uuid(payload.get("method_id"))).first()
        currency = method.currency if method else ""
        return f"{payload.get('amount', '')} {currency} · {payload.get('reference', '')}".strip()
    if op.kind in (Kind.LINE, Kind.MENU):
        item = menu.items().filter(pk=_uuid(payload.get("item_id"))).first()
        return f"{payload.get('quantity', '')} × {item.name if item else '?'}"
    return ""


def _uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
