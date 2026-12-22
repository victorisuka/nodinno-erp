"""Bons cadeaux (spécifications du Socle, 6.6 ; lot L6).

La vente est un encaissement qui crée un passif, pas un chiffre d'affaires : il n'est affecté
à aucune facture et ne devient pas un crédit du client. L'usage est un moyen de paiement
(`bon_cadeau`) qui réduit le solde ; le solde se recalcule à partir des usages, jamais
réécrit, et la base refuse tout dépassement (RG-PAI-09).
"""

import datetime
import secrets
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, sequences

from .. import pdf
from ..models import GiftCard, GiftCardUse, Payment, PaymentMethod
from . import documents, languages, payments, published

GIFT = payments.GIFT_SALE
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # Sans O, 0, I ni 1 : lisible au téléphone.


def _new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def balance(card) -> Decimal:
    """Montant moins les usages des encaissements non contrepassés."""
    used = card.uses.exclude(payment__status=Payment.Status.REVERSED).aggregate(t=Sum("amount"))
    return card.amount - (used["t"] or Decimal(0))


def state(card) -> str:
    if card.cancelled_at:
        return "annule"
    if card.valid_until < timezone.localdate():
        return "expire"
    return "epuise" if balance(card) <= 0 else "actif"


def sell(
    *,
    establishment_id,
    method_id,
    amount,
    idempotency_key,
    customer_id,
    valid_until=None,
    months=12,
    tendered=None,
    change_currency=None,
) -> tuple[GiftCard, bool]:
    """Vend un bon : un encaissement non affecté, puis le bon dans la devise du moyen."""
    method = PaymentMethod.objects.filter(pk=method_id, establishment_id=establishment_id).first()
    if method is None:
        raise Refused("Moyen de paiement inconnu.", code="MOYEN_INCONNU")
    if method.kind == PaymentMethod.Kind.GIFT_CARD:
        raise Refused(
            "Un bon cadeau ne s'achète pas avec un autre bon cadeau.", code="BON_POUR_BON"
        )
    today = timezone.localdate()
    valid_until = valid_until or (today + datetime.timedelta(days=round(months * 30.44)))
    if valid_until <= today:
        raise Refused("La date de validité doit être future.", code="VALIDITE_INVALIDE")
    existing = GiftCard.objects.filter(sale_payment__idempotency_key=idempotency_key).first()
    if existing:
        return existing, False
    with transaction.atomic():
        payment, created = payments.record(
            establishment_id=establishment_id,
            customer_id=customer_id,
            method_id=method_id,
            amount=amount,
            idempotency_key=idempotency_key,
            origin_type=GIFT,
            tendered=tendered,
            change_currency=change_currency,
        )
        if not created:
            card = GiftCard.objects.filter(sale_payment=payment).first()
            if card:
                return card, False
        for _attempt in range(5):
            try:
                with transaction.atomic():
                    card = GiftCard.objects.create(
                        code=_new_code(),
                        establishment_id=establishment_id,
                        customer_id=customer_id,
                        amount=payment.amount,
                        currency=payment.currency,
                        valid_until=valid_until,
                        sale_payment=payment,
                    )
                break
            except IntegrityError:
                continue
        else:
            raise Refused("Impossible de générer un code unique, réessayez.")
        audit.record(
            "gift_card.sell",
            card,
            after={
                "amount": str(card.amount),
                "currency": card.currency,
                "valid_until": str(valid_until),
            },
        )
        events.emit("gift_card.sold", payload={"gift_card_id": str(card.pk)})
        published.gift_card_sold(card)
    return card, True


def find(code) -> GiftCard:
    card = GiftCard.objects.filter(code=(code or "").strip().upper()).first()
    if card is None:
        raise Refused("Bon cadeau inconnu.", code="BON_INCONNU")
    return card


def redeem(payment, code) -> GiftCardUse:
    """Usage par un encaissement (appelé par payments.record) : verrou sur le bon (14.1)."""
    card = GiftCard.objects.select_for_update().filter(pk=find(code).pk).get()
    if card.cancelled_at:
        raise Refused("Ce bon cadeau est annulé.", code="BON_INVALIDE")
    establishment_day = sequences.operating_date(payment.establishment)
    if card.valid_until < establishment_day:
        raise Refused(f"Ce bon cadeau a expiré le {card.valid_until:%d/%m/%Y}.", code="BON_EXPIRE")
    if card.currency != payment.currency:
        raise Refused(
            f"Ce bon est en {card.currency} : choisissez le moyen « bon cadeau » "
            f"en {card.currency}.",
            code="DEVISE_NON_ACCEPTEE",
        )
    left = balance(card)
    if payment.amount > left:
        raise Refused(f"Solde du bon insuffisant ({left} {card.currency}).", code="BON_INSUFFISANT")
    use = GiftCardUse.objects.create(card=card, payment=payment, amount=payment.amount)
    audit.record(
        "gift_card.use", card, after={"amount": str(payment.amount), "payment": payment.number}
    )
    events.emit(
        "gift_card.used", payload={"gift_card_id": str(card.pk), "payment_id": str(payment.pk)}
    )
    published.gift_card_used(card, payment)
    return use


def cancel_sale(payment) -> None:
    """Contrepassation de la vente : le bon, s'il n'a jamais servi, est annulé."""
    card = GiftCard.objects.select_for_update().filter(sale_payment=payment).first()
    if card is None:
        return
    if card.uses.exclude(payment__status=Payment.Status.REVERSED).exists():
        raise Refused(
            "Ce bon a déjà servi : sa vente ne se contrepasse plus.",
            code="CONTREPASSATION_IMPOSSIBLE",
        )
    card.cancelled_at = timezone.now()
    card.save(update_fields=["cancelled_at", "updated_at"])
    audit.record("gift_card.cancel", card, after={"code": card.code})


def document(card, *, to="", sender="", message="", language="") -> dict:
    """Le bon à offrir, en PDF. Les noms et le message s'impriment sans être conservés. Un bon
    entamé montre ce qu'il vaut encore ; celui qui ne vaut plus rien ne s'imprime pas."""
    if state(card) != "actif":
        raise Refused("Ce bon n'est plus utilisable : il ne s'imprime pas.", code="BON_INVALIDE")
    hotel = card.establishment
    if language:
        language = languages.code(language)
    else:
        language = languages.of(card.customer, hotel) if card.customer else hotel.language
        language = languages.code(language)
    content = {
        "language": language,
        "code": card.code,
        "value": pdf._amount(balance(card), card.currency, language),
        "valid_until": languages.day(card.valid_until, language),
        "to": (to or "").strip(),
        "from": (sender or "").strip(),
        "message": (message or "").strip(),
        "hotel": {key: getattr(hotel, key) for key in ("name", "address", "phone", "email")},
    }
    letterhead = documents.letterhead(hotel, documents.GIFT_CARD, language, fallback=("color",))
    audit.record("gift_card.print", card, after={"language": language})
    prefix = languages.say(language, "bon-cadeau", "gift-voucher")
    return {
        "name": f"{prefix}-{card.code}.pdf",
        "content": content,
        "pdf": pdf.render_gift_card(content, letterhead),
    }
