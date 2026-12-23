"""Bon de commande en PDF et transmission au fournisseur (spécifications, 5.3)."""

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, files, outgoing
from apps.inventory.services import movements
from apps.socle.services import documents, languages

from .. import pdf
from ..models import PurchaseOrder, PurchaseOrderSending, PurchaseOrderVersion
from . import common, follow, orders, suppliers

Status, Channel, Kind = (
    PurchaseOrder.Status,
    PurchaseOrderSending.Channel,
    PurchaseOrderSending.Kind,
)
Content = PurchaseOrderVersion.Status


def content(order, version, language) -> dict:
    hotel, supplier = order.establishment, order.supplier
    warehouse, term = version.warehouse, version.payment_term
    address = supplier.addresses.order_by("position").first()
    lines = version.lines.order_by("position")
    fees = version.fees.order_by("position")
    totals = {}
    for row in (*lines, *fees):
        if row.tax_id:
            key = (row.tax_name, row.tax_rate)
            totals[key] = totals.get(key, 0) + row.total_tax
    return {
        "language": language,
        "hotel": {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")},
        "number": order.number,
        "version": version.number,
        "day": movements.day_of(order.establishment_id, version.submitted_at).isoformat(),
        "currency": order.currency,
        "supplier": {
            "name": supplier.name,
            "code": supplier.code,
            "address": ", ".join(v for v in (address.lines, address.city) if v) if address else "",
            "contact": " · ".join(
                v for v in (order.contact_name, order.contact_phone, order.contact_email) if v
            ),
        },
        "buyer": approvals.names([order.buyer_id]).get(order.buyer_id, ""),
        "warehouse": " · ".join(v for v in (warehouse.name, warehouse.location) if v)
        if warehouse
        else "",
        "expected_on": version.expected_on.isoformat() if version.expected_on else "",
        "payment_term": term.name if term else "",
        "note": version.note,
        "lines": [
            {
                "label": line.label,
                "reference": line.reference,
                "quantity": str(line.quantity),
                # « Carton (24 pièce) » : le fournisseur voit la contenance attendue.
                "unit": _unit(line),
                "unit_price": str(line.unit_price or 0),
                "discount": str(line.discount_percent),
                "total": str(line.total_ht),
                "expected_on": line.expected_on.isoformat() if line.expected_on else "",
            }
            for line in lines
        ],
        "fees": [{"kind": fee.kind, "total": str(fee.total_ht)} for fee in fees],
        "taxes": [
            {"name": name, "rate": str(rate), "amount": str(amount)}
            for (name, rate), amount in totals.items()
        ],
        "total_ht": str(version.total_ht),
        "total": str(version.total),
    }


def _unit(line) -> dict:
    return {
        "name": line.unit,
        "factor": str(line.factor),
        "stock": line.stock_item.unit if line.stock_item_id else "",
    }


def render(order, version, *, mention="") -> bytes:
    language = languages.code(order.supplier.language)
    letterhead = documents.letterhead(order.establishment, documents.PURCHASE_ORDER, language)
    return pdf.render_order(content(order, version, language), letterhead, mention=mention)


def keep(order, version):
    """Le bon d'une version approuvée, produit une seule fois et conservé (EF-TRA-11)."""
    return files.store(
        render(order, version), name=_name(order, version), content_type="application/pdf"
    )


def _name(order, version) -> str:
    return f"{order.number or 'commande-projet'}-v{version.number}.pdf"


def document(order, number=None) -> dict:
    """PDF d'une version : celui qui a été conservé, sinon un projet (RG-BCO-05)."""
    if order.direct:
        raise Refused(
            "Un achat direct n'a pas de bon de commande : ouvrez son bon de réception.",
            code="ACHAT_DIRECT",
        )
    versions = order.versions.select_related("document", "warehouse", "payment_term")
    if number:
        version = versions.get(number=number)
    else:
        # Sans version en cours : la dernière approuvée, pas une version abandonnée après elle.
        latest = F("approved_at").desc(nulls_last=True)
        version = orders.open_of(order) or versions.order_by(latest, "-number").first()
    made = (
        files.read(version.document)
        if version.document_id
        else render(order, version, mention=pdf.DRAFT)
    )
    return {"name": _name(order, version), "pdf": made}


def send(
    order_id, *, expected_version, channel, email="", message="", sent_on=None
) -> PurchaseOrder:
    """Transmet la version en vigueur, ou l'avis d'annulation d'une commande déjà reçue."""
    with transaction.atomic():
        order = common.locked(PurchaseOrder, order_id, expected_version)
        notice = order.status == Status.CANCELLED
        if notice:
            if not orders.notice_due(order):
                raise Refused("Le fournisseur n'a pas à être prévenu.", code="AVIS_INUTILE")
        elif order.status not in PurchaseOrder.LIVE:
            raise Refused(
                "Une commande non approuvée ne s'envoie pas.", code="COMMANDE_NON_APPROUVEE"
            )
        else:
            suppliers.available(order.establishment_id, order.supplier_id)
        kind = Kind.CANCELLATION if notice else Kind.ORDER
        _transmit(order, kind, channel, email, message, sent_on)
    return order


def _transmit(order, kind, channel, email, message, sent_on) -> None:
    """Note l'envoi, et le confie à la messagerie si c'est un e-mail."""
    version = orders.current_of(order)
    sending = PurchaseOrderSending(
        order_version=version,
        kind=kind,
        channel=channel,
        sent_by_id=current().user_id,
        message=message.strip(),
    )
    after = {"version": version.number, "kind": sending.kind, "channel": channel}
    if channel == Channel.EMAIL:
        recipient = email.strip() or order.contact_email
        if not recipient:
            raise Refused(
                "Ce fournisseur n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE"
            )
        outgoing.queue(sending, recipient)
        # Une autre adresse que celles de la fiche est tracée (16.5) ; l'envoi la garde.
        known = {c.email.casefold() for c in order.supplier.contacts.all() if c.email}
        after["other_address"] = recipient.casefold() not in known
    else:
        today = movements.day_of(order.establishment_id)
        if sent_on and sent_on > today:
            raise Refused("L'envoi ne peut pas être à venir.", code="DATE_INVALIDE")
        sending.status = outgoing.SENT
        sending.sent_at, sending.sent_on = timezone.now(), sent_on or today
    sending.save()
    audit.record("purchase_order.send", order, after=after)
    if sending.status == outgoing.SENT:
        _transmitted(order, version, sending)
    else:
        _deliver_soon()
    orders._touch(order)


def chase(order_id, *, expected_version, channel, email="", message="", sent_on=None):
    """Relance d'une livraison en retard : e-mail prérempli, ou autre moyen déclaré (10.1)."""
    with transaction.atomic():
        order = common.locked(PurchaseOrder, order_id, expected_version)
        if order.status != Status.SENT or not follow.overdue(order):
            raise Refused(
                "Seule une commande envoyée et en retard se relance.", code="COMMANDE_PAS_EN_RETARD"
            )
        _transmit(order, Kind.REMINDER, channel, email, message, sent_on)
    return order


def _transmitted(order, version, sending) -> None:
    """La commande devient « envoyée » quand elle est partie, pas quand on l'a demandé."""
    if sending.kind == Kind.ORDER and order.status == Status.APPROVED:
        order.status = Status.SENT
        orders._publish("order_sent", order, version, channel=sending.channel)


def _deliver_soon() -> None:
    organisation_id = str(current().organisation_id)

    def later():
        from ..tasks import deliver_orders

        deliver_orders.delay(organisation_id=organisation_id)

    transaction.on_commit(later)


def _compose(sending):
    version = sending.order_version
    order = version.order
    notice, reminder = sending.kind == Kind.CANCELLATION, sending.kind == Kind.REMINDER
    # Annulée ou remplacée pendant une panne de réseau : le message n'a plus lieu d'être.
    if not notice and (order.status not in PurchaseOrder.LIVE or version.status != Content.CURRENT):
        return None
    if reminder and not follow.overdue(order):
        return None  # Livrée, ou promise pour plus tard, depuis la demande.
    say, lang = languages.say, languages.code(order.supplier.language)
    hotel, number = order.establishment, order.number
    if notice:
        subject = say(
            lang, f"annulation de la commande {number}", f"cancellation of order {number}"
        )
        text = say(
            lang,
            f"Nous annulons notre commande {number}. Merci de ne pas la livrer.",
            f"We are cancelling our order {number}. Please do not deliver it.",
        )
        attached = render(order, version, mention=pdf.CANCELLED)
    elif reminder:
        day = languages.day(follow.due(order), lang)
        subject = say(lang, f"livraison de la commande {number}", f"delivery of order {number}")
        text = say(
            lang,
            f"Notre commande {number}, attendue le {day}, ne nous est pas encore entièrement "
            "parvenue. Merci de nous indiquer la date de livraison.",
            f"Our order {number}, expected on {day}, has not been fully delivered yet. "
            "Please let us know the delivery date.",
        )
        attached = files.read(version.document)
    else:
        subject = say(lang, f"commande {number}", f"purchase order {number}")
        text = say(
            lang,
            f"Veuillez trouver ci-joint notre commande {number}.",
            f"Please find attached our purchase order {number}.",
        )
        if version.number > 1:
            text += " " + say(
                lang,
                f"Cette version {version.number} remplace la précédente.",
                f"This version {version.number} replaces the previous one.",
            )
        if version.expected_on:
            day = languages.day(version.expected_on, lang)
            text += "\n\n" + say(
                lang,
                f"Merci de nous confirmer la livraison pour le {day}.",
                f"Please confirm delivery by {day}.",
            )
        attached = files.read(version.document)
    parts = [
        say(lang, "Bonjour,", "Dear supplier,"),
        sending.message,
        text,
        "\n".join(v for v in (hotel.name, hotel.phone, hotel.email) if v),
    ]
    colon = say(lang, " :", ":")
    return (
        f"{hotel.name}{colon} {subject}",
        "\n\n".join(p for p in parts if p) + "\n",
        [(_name(order, version), attached, "application/pdf")],
    )


def _finished(sending) -> None:
    order = PurchaseOrder.objects.select_for_update().get(pk=sending.order_version.order_id)
    if sending.status == outgoing.SENT and sending.order_version.status == Content.CURRENT:
        _transmitted(order, sending.order_version, sending)
    audit.record("purchase_order.send_result", order, after={"status": sending.status})
    orders._touch(order)


def deliver() -> int:
    return outgoing.deliver(PurchaseOrderSending, _compose, _finished)
