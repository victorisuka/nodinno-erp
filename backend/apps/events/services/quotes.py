"""Devis d'un dossier : versions, remise, envoi, réponse du client (9.2 et 9.6).

Une version envoyée est figée ici et dans la base. Un seul brouillon à la fois, une seule
version acceptée à la fois. Le dossier se verrouille toujours avant le devis.
"""

import datetime
from decimal import Decimal
from uuid import uuid4

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import approvals, audit, files, images, outgoing, parameters, uploads
from apps.socle.services import customers, money, taxes

from ..models import Booking, LineFamily, Quote, QuoteLine, QuoteSending, Service, SpaceRate, Terms
from . import common, occupancy, offers, options, slots

Status, Channel = Quote.Status, QuoteSending.Channel
KIND = "event_discount"
DISCOUNT, MARGIN = "event_quote.discount", "event_quote.view_margin"
DAYS = "events.quote_days"
DECREASE = "events.decrease_percent"
OPEN = (Status.DRAFT, Status.PENDING)
MAX_LINES = 200
LINE = (
    "key",
    "service_id",
    "package",
    "family",
    "label",
    "on_date",
    "per_person",
    "quantity",
    "unit_price",
    "discount_percent",
    "sales_family",
    "cost",
)


def today(establishment_id) -> datetime.date:
    return timezone.now().astimezone(common.zone(establishment_id)).date()


def _open_booking(booking_id) -> Booking:
    booking = common.locked(Booking, booking_id)
    if booking.status not in slots.EDITABLE:
        raise common.closed(booking)
    return booking


def _locked(quote_id, expected_version=None) -> tuple[Booking, Quote]:
    booking = _open_booking(Quote.objects.values_list("booking_id", flat=True).get(pk=quote_id))
    quote = common.locked(Quote, quote_id, expected_version)
    quote.booking = booking
    return booking, quote


def _draft(quote) -> None:
    if quote.status == Status.PENDING:
        raise Refused(
            "Ce devis attend l'accord d'un responsable : retirez la demande pour le modifier.",
            code="VERSION_EN_ATTENTE",
        )
    if quote.status != Status.DRAFT:
        raise Refused(
            "Un devis envoyé ne se modifie pas : préparez la version suivante.", code="DEVIS_FIGE"
        )


def _touch(quote) -> None:
    quote.version += 1
    quote.save()
    common.changed()


def _trace(quote) -> dict:
    return {
        "number": quote.number,
        "status": quote.status,
        "total": str(quote.total),
        "discount": str(quote.total_discount),
        "currency": quote.currency,
        "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
    }


# Montants.


def _calculated(quote, lines, booking) -> dict:
    # Taxes du jour de l'événement si elles sont déjà connues ; la facture les recalculera.
    day = max(booking.starts_on, today(booking.establishment_id))
    return taxes.calculate(
        [
            taxes.Line(
                quantity=line.count,
                unit_price=line.unit_price,
                family=line.sales_family,
                discount_percent=line.discount_percent,
                label=line.label,
            )
            for line in lines
        ],
        establishment_id=booking.establishment_id,
        currency=quote.currency,
        on_date=day,
        customer_id=booking.customer_id,
    )


def _price(quote, lines, booking) -> None:
    """Montants du Socle (RG-DVS-04) ; l'hébergement est à part : l'hôtel le facture."""
    billed = [line for line in lines if line.family != LineFamily.LODGING]
    lodging = [line for line in lines if line.family == LineFamily.LODGING]
    result, rooms = _calculated(quote, billed, booking), _calculated(quote, lodging, booking)
    for line, row in (
        *zip(billed, result["lines"], strict=True),
        *zip(lodging, rooms["lines"], strict=True),
    ):
        line.total_ht, line.total = row["total_ht"], row["total"]
    quote.total_ht, quote.total_tax, quote.total = (
        result["total_ht"],
        result["total_tax"],
        result["total"],
    )
    quote.total_discount = sum((row["discount"] for row in result["lines"]), Decimal(0))
    quote.total_lodging = rooms["total"]
    quote.taxes = [
        {"name": _tax_name(row, result["lines"]), "amount": str(row["amount"])}
        for row in result["taxes"]
    ]


def _tax_name(row, lines) -> str:
    """« TVA (16 %) » ; un nom qui dit déjà son taux, ou un montant fixe, reste tel quel."""
    kinds = {tax["code"]: tax["kind"] for line in lines for tax in line["taxes"]}
    if "%" in row["name"] or kinds[row["code"]] != "pourcentage":
        return row["name"]
    return f"{row['name']} ({row['rate'].normalize():f} %)".replace(".", ",")


def margin(quote, lines) -> dict:
    """Marge prévue, hors taxe : lignes dont le coût est connu, et combien n'en ont pas."""
    billed = [line for line in lines if line.family != LineFamily.LODGING]
    known = [line for line in billed if line.cost is not None]
    cost = sum((line.cost * line.count for line in known), Decimal(0))
    sold = sum((line.total_ht for line in known), Decimal(0))
    return {
        "cost": money.quantize(cost, quote.currency),
        "margin": money.quantize(sold - cost, quote.currency),
        "percent": ((sold - cost) * 100 / sold).quantize(Decimal("0.1")) if sold else None,
        "unknown": len(billed) - len(known),
    }


# Écriture d'un brouillon.


def create(booking_id, *, user_id=None) -> Quote:
    """Première version, vide ; les suivantes partent de la précédente (`revise`)."""
    with transaction.atomic():
        booking = _open_booking(booking_id)
        if booking.quotes.exists():
            raise Refused(
                "Ce dossier a déjà un devis : préparez sa version suivante.", code="DEVIS_EXISTANT"
            )
        terms = offers.of_place(Terms, booking.establishment_id).filter(is_default=True).first()
        quote = Quote.objects.create(
            booking=booking,
            number=1,
            currency=approvals.currency_of(booking.establishment_id),
            guests=booking.expected,
            terms=terms,
            authors=[str(user_id)] if user_id else [],
            created_by_id=user_id,
        )
        audit.record("event_quote.create", quote, after=_trace(quote))
        common.changed()
    return quote


def _cost(raw, old, service, may_see):
    """Un coût que la personne ne voit pas ne se perd pas quand elle enregistre."""
    if "cost" in raw and (may_see or raw["family"] == LineFamily.PROVIDER):
        return raw["cost"]
    if old is not None:
        return old.cost
    return service.cost if service else None


def _lines(quote, booking, rows, may_see) -> list[QuoteLine]:
    if len(rows) > MAX_LINES:
        raise Refused(f"Un devis compte {MAX_LINES} lignes au plus.", code="DEVIS_TROP_LONG")
    before = {line.pk: line for line in quote.lines.all()}
    services = {
        s.pk: s
        for s in Service.objects.filter(
            establishment_id=booking.establishment_id, pk__in=[r.get("service_id") for r in rows]
        )
    }
    known, lines, used = {}, [], set()
    for position, raw in enumerate(rows, start=1):
        old = before.get(raw.get("id"))
        if raw.get("id") and (old is None or old.pk in used):
            raise Refused("Une ligne de ce devis n'existe plus.", code="ELEMENT_INCONNU")
        used.add(raw.get("id"))
        service = services.get(raw.get("service_id"))
        if raw.get("service_id") and service is None:
            raise Refused("Prestation inconnue.", code="ELEMENT_INCONNU")
        code = raw["sales_family"]
        known[code] = known.get(code) or offers.sales_family(code)
        discount = raw.get("discount_percent") or Decimal(0)
        if discount and raw["family"] == LineFamily.LODGING:
            raise Refused(
                "Le prix des chambres se décide avec l'hôtel : pas de remise sur cette ligne.",
                code="REMISE_INVALIDE",
            )
        lines.append(
            QuoteLine(
                quote=quote,
                position=position,
                key=old.key if old else uuid4(),
                service=service,
                package=common.text(raw.get("package")),
                family=raw["family"],
                label=common.needed(raw["label"], "Décrivez chaque ligne.", "LIBELLE_OBLIGATOIRE"),
                on_date=raw.get("on_date"),
                per_person=raw["per_person"],
                quantity=raw["quantity"],
                unit_price=raw["unit_price"],
                discount_percent=discount,
                sales_family=code,
                cost=_cost(raw, old, service, may_see),
            )
        )
    return lines


def save(quote_id, *, expected_version, lines, held, user_id=None, **values) -> Quote:
    """Enregistre tout le brouillon ; un accord déjà donné sur la remise ne vaut plus."""
    with transaction.atomic():
        booking, quote = _locked(quote_id, expected_version)
        _draft(quote)
        before, place = _trace(quote), booking.establishment_id
        quote.guests = values["guests"]
        quote.note = common.text(values.get("note"))
        quote.valid_until = _until(place, values.get("valid_until"))
        terms_id = values.get("terms_id")
        if terms_id and terms_id != quote.terms_id:
            if not offers.of_place(Terms, place).filter(pk=terms_id).exists():
                raise Refused("Conditions inconnues ou archivées.", code="ELEMENT_INCONNU")
        quote.terms_id = terms_id
        rows = _lines(quote, booking, lines, held.has(MARGIN, place))
        _price(quote, rows, booking)
        quote.lines.all().delete()
        for row in rows:
            row.save()
        quote.discount_approved = None
        if user_id and str(user_id) not in quote.authors:
            quote.authors = [*quote.authors, str(user_id)]
        _touch(quote)
        audit.record("event_quote.edit", quote, before=before, after=_trace(quote))
    return quote


def _until(establishment_id, day):
    if day is not None and day < today(establishment_id):
        raise Refused("La date de validité est déjà passée.", code="DATE_PASSEE")
    return day


def delete(quote_id, *, expected_version) -> None:
    """Un brouillon jamais envoyé disparaît ; une version envoyée reste."""
    with transaction.atomic():
        _, quote = _locked(quote_id, expected_version)
        _draft(quote)
        audit.record("event_quote.delete", quote, before=_trace(quote))
        quote.lines.all().delete()
        quote.delete()
        common.changed()


def revise(quote_id, *, user_id=None) -> Quote:
    """Version suivante, préremplie ; celle-ci reste valable jusqu'à l'envoi de l'autre."""
    with transaction.atomic():
        booking, source = _locked(quote_id)
        if booking.quotes.filter(status__in=OPEN).exists():
            raise Refused(
                "Une nouvelle version est déjà en préparation.", code="VERSION_EN_ATTENTE"
            )
        last = booking.quotes.aggregate(last=Max("number"))["last"]
        place = booking.establishment_id
        terms = source.terms
        if terms is None or terms.status != "actif":
            terms = offers.of_place(Terms, place).filter(is_default=True).first()
        quote = Quote.objects.create(
            booking=booking,
            number=last + 1,
            currency=source.currency,
            guests=booking.expected,
            note=source.note,
            terms=terms,
            authors=[str(user_id)] if user_id else [],
            created_by_id=user_id,
        )
        rows = [
            QuoteLine(quote=quote, position=i, **{name: getattr(line, name) for name in LINE})
            for i, line in enumerate(source.lines.order_by("position"), start=1)
        ]
        if rows:
            _price(quote, rows, booking)
        for row in rows:
            row.save()
        quote.save()
        audit.record("event_quote.revise", quote, after={**_trace(quote), "from": source.number})
        common.changed()
    return quote


FIELDS = ("label", "on_date", "unit_price", "discount_percent")


def differences(quote) -> list[dict]:
    """Lignes ajoutées, retirées et changées depuis la version précédente (9.2)."""
    previous = (
        Quote.objects.filter(booking_id=quote.booking_id, number__lt=quote.number)
        .order_by("-number")
        .first()
    )
    if previous is None:
        return []
    old = {line.key: line for line in previous.lines.select_related("quote").order_by("position")}
    new = {line.key: line for line in quote.lines.select_related("quote").order_by("position")}
    rows = []
    for key, line in new.items():
        was = old.get(key)
        if was is None:
            rows.append({"change": "ajoutee", "before": None, "after": line})
        elif was.count != line.count or any(getattr(was, f) != getattr(line, f) for f in FIELDS):
            rows.append({"change": "changee", "before": was, "after": line})
    rows += [
        {"change": "retiree", "before": line, "after": None}
        for key, line in old.items()
        if key not in new
    ]
    return rows


# Prix des salles, repris des réglages de l'espace.


def room_prices(booking) -> list[dict]:
    """Pour chaque créneau du dossier, les prix saisis qui valent ce jour-là."""
    currency, rows = approvals.currency_of(booking.establishment_id), []
    found = booking.slots.select_related("space").prefetch_related("space__rates")
    for slot in found.order_by("starts_at", "pk"):
        day = slot.business_date
        for rate in slot.space.rates.all():
            if (
                rate.currency != currency
                or (rate.starts_on and day < rate.starts_on)
                or (rate.ends_on and day > rate.ends_on)
                or (rate.weekdays and day.isoweekday() not in rate.weekdays)
            ):
                continue
            hours = Decimal((slot.ends_at - slot.starts_at).total_seconds()) / 3600
            rows.append(
                {
                    "slot_id": slot.pk,
                    "space": slot.space.name,
                    "on_date": day,
                    "starts_at": slot.starts_at,
                    "ends_at": slot.ends_at,
                    "unit": rate.unit,
                    "season": rate.season,
                    "quantity": hours.quantize(Decimal("0.01"))
                    if rate.unit == SpaceRate.Unit.HOUR
                    else Decimal(1),
                    "unit_price": rate.price,
                }
            )
    return rows


# Remise au-dessus du plafond : approbation commune du CORE.


def decrease(quote, booking) -> Decimal:
    """Ce qu'une version retire à un événement confirmé, si le seuil est dépassé (RG-DVS-07)."""
    if booking.status != Booking.Status.CONFIRMED:
        return Decimal(0)
    sold = booking.quotes.filter(status=Status.ACCEPTED).first()
    if sold is None or sold.currency != quote.currency:
        return Decimal(0)
    lost = sold.total - quote.total
    allowed = sold.total * parameters.get(DECREASE, booking.establishment_id) / 100
    return lost if lost > allowed else Decimal(0)


def _in_main(quote, booking) -> tuple[Decimal, str]:
    """Le plus grand des deux montants à accorder : la remise, ou la baisse après confirmation."""
    amount = max(quote.total_discount, decrease(quote, booking))
    main = approvals.currency_of(booking.establishment_id)
    if main == quote.currency:
        return amount, main
    return money.convert(amount, quote.currency, main)["amount"], main


def needs_approval(quote, booking, held) -> bool:
    """Le plafond est un montant de remise, dans la devise principale : le même que celui du
    circuit d'approbation."""
    if not quote.total_discount and not decrease(quote, booking):
        return False
    # Un accord vaut pour ce contenu exact : la moindre modification l'efface.
    if quote.discount_approved is not None and quote.discount_approved >= quote.total_discount:
        return False
    try:
        cap = held.limit(DISCOUNT, booking.establishment_id)
    except KeyError:
        cap = Decimal(0)
    return cap is not None and _in_main(quote, booking)[0] > cap


def ask_approval(quote_id, *, expected_version, held) -> Quote:
    with transaction.atomic():
        booking, quote = _locked(quote_id, expected_version)
        _draft(quote)
        if not needs_approval(quote, booking, held):
            raise Refused("Ce devis ne demande aucun accord.", code="ACCORD_INUTILE")
        amount, currency = _in_main(quote, booking)
        approvals.submit(
            KIND,
            establishment_id=booking.establishment_id,
            object_id=quote.pk,
            reference=str(quote),
            title=booking.title,
            amount=amount,
            currency=currency,
            authors=quote.authors,
            version=quote.number,
        )
        quote.status = Status.PENDING
        _touch(quote)
        audit.record("event_quote.ask_discount", quote, after=_trace(quote))
    return quote


def withdraw_approval(quote_id, *, expected_version) -> Quote:
    with transaction.atomic():
        _, quote = _locked(quote_id, expected_version)
        if quote.status != Status.PENDING:
            raise Refused("Aucun accord n'est attendu sur ce devis.", code="ACCORD_INUTILE")
        approvals.cancel(KIND, quote.pk)
        quote.status = Status.DRAFT
        _touch(quote)
    return quote


def decided(approval) -> None:
    """Réponse du circuit : le devis redevient un brouillon, avec ou sans l'accord."""
    booking_id = Quote.objects.values_list("booking_id", flat=True).get(pk=approval.object_id)
    common.locked(Booking, booking_id)
    quote = common.locked(Quote, approval.object_id)
    if quote.status != Status.PENDING:
        return
    agreed = approval.status == approvals.Status.APPROVED
    quote.status = Status.DRAFT
    quote.discount_approved = quote.total_discount if agreed else None
    _touch(quote)
    audit.record("event_quote.discount", quote, after={**_trace(quote), "agreed": agreed})


# Envoi.


def _facts(booking) -> dict:
    """Créneaux tels que le client les lit ; l'heure est celle du lieu."""
    zone = common.zone(booking.establishment_id)
    return {
        "type": booking.type,
        "starts_on": booking.starts_on.isoformat(),
        "ends_on": booking.ends_on.isoformat(),
        "slots": [
            {
                "space_id": str(slot.space_id),
                "space": slot.space.name,
                "layout": slot.layout,
                "guests": slot.guests,
                "starts_at": slot.starts_at.astimezone(zone).isoformat(timespec="minutes"),
                "ends_at": slot.ends_at.astimezone(zone).isoformat(timespec="minutes"),
            }
            for slot in booking.slots.select_related("space").order_by("starts_at", "pk")
        ],
    }


def _client(booking) -> dict:
    customer = booking.customer
    address = customer.addresses.filter(kind="facturation").first() or customer.addresses.first()
    return {
        "name": customer.display_name,
        "address": ", ".join(v for v in (address.lines, address.city) if v) if address else "",
        "contact": " · ".join(v for v in (booking.contact_name, booking.contact_phone) if v),
        "title": booking.title,
    }


def outdated(quote) -> bool:
    """Le dossier a-t-il changé de salle ou d'heure depuis l'envoi ?"""
    if quote.status in OPEN:
        return False
    keys = ("space_id", "starts_at", "ends_at")

    def periods(facts):
        # L'instant compte, pas son écriture : le fuseau du lieu a pu changer entre-temps.
        return sorted(
            (s["space_id"], *(datetime.datetime.fromisoformat(s[k]) for k in keys[1:]))
            for s in facts.get("slots", ())
        )

    return periods(quote.facts) != periods(_facts(quote.booking))


def send(quote_id, *, expected_version, held, channel, email="", message="", user_id=None) -> Quote:
    """Fige la version et la remet au client ; une version déjà envoyée se remet encore."""
    from . import quote_documents

    with transaction.atomic():
        booking, quote = _locked(quote_id, expected_version)
        place = booking.establishment_id
        if quote.status == Status.SENT:
            _still_valid(quote, place)
        else:
            _draft(quote)
            lines = list(quote.lines.order_by("position"))
            for line in lines:
                line.quote = quote
            if not lines:
                raise Refused("Ce devis n'a aucune ligne.", code="DEVIS_VIDE")
            if quote.terms is None:
                raise Refused(
                    "Choisissez les conditions du contrat : le client doit connaître le barème"
                    " d'annulation.",
                    code="CONDITIONS_OBLIGATOIRES",
                )
            _price(quote, lines, booking)
            if needs_approval(quote, booking, held):
                raise Refused(
                    "Ce devis baisse un événement confirmé : demandez l'accord d'un responsable."
                    if decrease(quote, booking)
                    else "Cette remise dépasse votre plafond : demandez l'accord d'un responsable.",
                    code="REMISE_A_APPROUVER",
                )
            if quote.valid_until is None:
                days = parameters.get(DAYS, place)
                quote.valid_until = today(place) + datetime.timedelta(days=days)
            _until(place, quote.valid_until)
            QuoteLine.objects.bulk_update(lines, ["total_ht", "total"])
            quote.terms_copy = offers.copy_of(quote.terms)
            quote.facts, quote.client = _facts(booking), _client(booking)
            quote.sent_at = timezone.now()
            quote.document = quote_documents.keep(quote, lines)
            for older in booking.quotes.filter(status=Status.SENT):
                _end(older, Status.REPLACED)
            quote.status = Status.SENT
            _touch(quote)
            audit.record("event_quote.send", quote, after=_trace(quote))
        _hand_over(quote, booking, channel, email, message, user_id)
        common.changed()
    return quote


def _hand_over(quote, booking, channel, email, message, user_id) -> None:
    from . import quote_documents

    sending = QuoteSending(
        quote=quote, channel=channel, message=common.text(message), sent_by_id=user_id
    )
    if channel == Channel.EMAIL:
        recipient = common.text(email) or customers.email_of(booking.customer)
        if not recipient:
            raise Refused("Ce client n'a pas d'e-mail : saisissez-en un.", code="EMAIL_OBLIGATOIRE")
        outgoing.queue(sending, recipient)
        quote_documents.deliver_soon()
    else:
        sending.status, sending.sent_at = outgoing.SENT, timezone.now()
    sending.save()
    audit.record("event_quote.hand_over", quote, after={"channel": channel})


def _end(quote, status, reason="") -> None:
    before = {"status": quote.status}
    quote.status, quote.closed_reason = status, reason
    _touch(quote)
    audit.record("event_quote.close", quote, before=before, after={"status": status, "why": reason})


# Réponse du client.


def _still_valid(quote, establishment_id) -> None:
    if quote.valid_until < today(establishment_id):
        raise Refused(
            "La validité de ce devis est dépassée : préparez une nouvelle version.",
            code="DEVIS_EXPIRE",
        )


def _awaiting(quote) -> None:
    if quote.status == Status.EXPIRED:
        raise Refused(
            "La validité de ce devis est dépassée : préparez une nouvelle version.",
            code="DEVIS_EXPIRE",
        )
    if quote.status != Status.SENT:
        raise Refused("Ce devis n'attend pas de réponse.", code="DEVIS_SANS_REPONSE")


def _proof(kind, content):
    if kind == Quote.Agreement.SIGNATURE:
        image = images.clean(content, size=(1200, 600), kind="JPEG", code="SIGNATURE")
        return files.store(image, name="signature.jpg", content_type="image/jpeg")
    safe, content_type, extension = uploads.checked(content)
    return files.store(safe, name=f"accord.{extension}", content_type=content_type)


def accept(quote_id, *, expected_version, kind, name, content, device="", user_id=None) -> Quote:
    """Accord du client. L'espace se contrôle à nouveau (RG-DVS-03), les autres versions
    n'ont plus cours (RG-DVS-02), et le contrat s'établit sur cette version."""
    from . import deposits, quote_documents, sheets

    # Avant tout verrou : libère les options échues, la nôtre comprise.
    options.release_due()
    with transaction.atomic():
        booking, quote = _locked(quote_id, expected_version)
        _awaiting(quote)
        _still_valid(quote, booking.establishment_id)
        if outdated(quote):
            raise Refused(
                "Les créneaux ont changé depuis l'envoi : le client doit recevoir une nouvelle"
                " version.",
                code="DEVIS_DEPASSE",
            )
        name = common.needed(name, "Qui a donné son accord ?", "NOM_OBLIGATOIRE")
        _hold(booking)
        for other in booking.quotes.exclude(pk=quote.pk).filter(
            status__in=(Status.SENT, Status.ACCEPTED)
        ):
            if other.status == Status.ACCEPTED:
                _end(other, Status.REPLACED)
            else:
                _end(other, Status.REFUSED, "Une autre version a été acceptée.")
        quote.status, quote.accepted_at = Status.ACCEPTED, timezone.now()
        quote.accepted_name, quote.accepted_by_id = name, user_id
        quote.agreement_kind = kind
        quote.agreement = _proof(kind, content)
        quote.agreement_device = common.text(device)[:300]
        files.read(quote.document)  # Refuse un document altéré depuis l'envoi.
        quote.document_sha256 = quote.document.sha256
        quote.contract = quote_documents.contract(quote)
        _touch(quote)
        day = today(booking.establishment_id)
        deposits.plan(booking, quote, day)
        if booking.status == Booking.Status.CONFIRMED:  # Avenant : le minimum suit le contrat.
            _guarantee(booking, quote, day)
        sheets.follow_booking(booking)
        audit.record(
            "event_quote.accept",
            quote,
            after={**_trace(quote), "kind": kind, "document": quote.document_sha256},
        )
    return quote


def _guarantee(booking, quote, day) -> None:
    from . import outcome

    if day > outcome.guaranteed_until(booking) and quote.guests < booking.guaranteed:
        return
    booking.guaranteed = quote.guests
    booking.version += 1
    booking.save(update_fields=["guaranteed", "version", "updated_at"])


def _hold(booking) -> None:
    """L'espace est-il encore libre ? Une demande reprend une option, le temps de l'acompte."""
    lines = list(booking.slots.select_related("space").order_by("starts_at"))
    if not lines:
        return
    if booking.status == Booking.Status.REQUEST:
        options.take(booking.pk, expected_version=None)
        booking.refresh_from_db()
        return
    occupancy.lock(lines)
    for slot in lines:  # Une option de second rang ne suffit pas pour vendre.
        occupancy.hold(slot)


def refuse(quote_id, *, expected_version, reason) -> Quote:
    with transaction.atomic():
        _, quote = _locked(quote_id, expected_version)
        _awaiting(quote)
        reason = common.needed(reason, "Dites pourquoi le client refuse.", "MOTIF_OBLIGATOIRE")
        _end(quote, Status.REFUSED, reason)
    return quote


def booking_lost(booking, reason, *, keep_contract=False) -> None:
    """Le client renonce : plus aucune version n'attend de réponse.

    `keep_contract` : la version signée reste acceptée, elle fonde la pénalité.
    """
    for quote in booking.quotes.filter(status__in=(Status.PENDING, Status.SENT, Status.ACCEPTED)):
        if quote.status == Status.PENDING:
            unsubmit(quote)
        elif quote.status == Status.SENT or not keep_contract:
            _end(quote, Status.REFUSED, reason)


def unsubmit(quote) -> None:
    """Le dossier n'attend plus l'accord demandé."""
    approvals.cancel(KIND, quote.pk)
    quote.status = Status.DRAFT
    _touch(quote)


def expire() -> int:
    """Fin de validité, à minuit de l'établissement ; le commercial est prévenu."""
    latest = timezone.now().date() + datetime.timedelta(days=1)
    due = Quote.objects.filter(status=Status.SENT, valid_until__lt=latest)
    days, count = {}, 0
    for pk, booking_id, place, until in list(
        due.values_list("pk", "booking_id", "booking__establishment_id", "valid_until")
    ):
        days.setdefault(place, today(place))
        if until >= days[place]:
            continue
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update(skip_locked=True).filter(pk=booking_id).first()
            )
            quote = booking and due.select_for_update().filter(pk=pk).first()
            if not quote:
                continue
            _end(quote, Status.EXPIRED)
            common.tell(
                booking.owner_id,
                "events.quote_expired",
                number=booking.number,
                title=booking.title,
                version=quote.number,
            )
            count += 1
    return count


def forget(customer) -> None:
    """Anonymisation : identité, messages et fichiers signés s'effacent ; les montants restent."""
    found = Quote.objects.filter(booking__customer=customer)
    for quote in found.select_related("document", "agreement", "contract"):
        stored = [f for f in (quote.document, quote.agreement, quote.contract) if f]
        quote.document = quote.agreement = quote.contract = None
        quote.client, quote.accepted_name, quote.agreement_device = {}, "", ""
        quote.closed_reason = quote.note = ""
        quote.save()
        for file in stored:
            files.remove(file)
    QuoteSending.objects.filter(quote__in=found).update(email="", message="")
