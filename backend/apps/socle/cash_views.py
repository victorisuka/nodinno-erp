"""Caisses, sessions de caisse et bons cadeaux : /api/v1/socle/… (Socle, 11.1, lot L6)."""

from decimal import Decimal
from uuid import UUID

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import Establishment, User
from apps.core.tenant import ESTABLISHMENT_HEADER

from .models import CashRegister, CashSession, GiftCard
from .payment_views import KEY_HEADER, text
from .services import cash, cash_reports, gift_cards, languages, money
from .views import SocleView, headers, valid


class CashRegisterSerializer(serializers.ModelSerializer):
    currencies = serializers.ListField(child=serializers.CharField())
    current_session = serializers.SerializerMethodField()

    class Meta:
        model = CashRegister
        fields = ["id", "code", "name", "currency", "currencies", "active", "current_session"]

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_current_session(self, register):
        """Qui tient la caisse en ce moment (RG-CAI-01)."""
        session = register.sessions.filter(
            status__in=[CashSession.Status.OPEN, CashSession.Status.CLOSING]
        ).first()
        if session is None:
            return None
        return {"id": str(session.pk), "status": session.status, "cashier": cashier(session)}


class CashRegisterInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,30}$")
    name = serializers.CharField(max_length=100)
    currency = serializers.CharField(max_length=3)
    currencies = serializers.ListField(child=serializers.CharField(max_length=3), required=False)


class CashRegisterEdit(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False)
    currencies = serializers.ListField(child=serializers.CharField(max_length=3), required=False)
    active = serializers.BooleanField(required=False)


def cashier(session) -> str:
    user = User.objects.filter(pk=session.opened_by_id).first()
    return f"{user.first_name} {user.last_name}".strip() if user else ""


class CashFaceSerializer(serializers.Serializer):
    face = serializers.CharField()
    quantity = serializers.IntegerField()


class CashCountSerializer(serializers.Serializer):
    currency = serializers.CharField()
    opening_float = serializers.CharField()
    expected = serializers.CharField(allow_null=True)
    counted = serializers.CharField(allow_null=True)
    difference = serializers.CharField(allow_null=True)
    denominations = CashFaceSerializer(many=True)
    faces = serializers.ListField(child=serializers.CharField())  # Coupures à proposer.


class CashMovementSerializer(serializers.Serializer):
    kind = serializers.CharField()
    amount = serializers.CharField()
    currency = serializers.CharField()
    reason = serializers.CharField()
    reference = serializers.CharField()
    payment_number = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField()


class CashSummarySerializer(serializers.Serializer):
    method = serializers.CharField()
    currency = serializers.CharField()
    total = serializers.CharField()


class CashSessionRowSerializer(serializers.ModelSerializer):
    register_code = serializers.CharField(source="register.code")
    register_name = serializers.CharField(source="register.name")
    cashier = serializers.SerializerMethodField()
    forgotten = serializers.SerializerMethodField()
    has_difference = serializers.SerializerMethodField()

    class Meta:
        model = CashSession
        fields = [
            "id",
            "status",
            "register_id",
            "register_code",
            "register_name",
            "opened_by_id",
            "cashier",
            "opened_at",
            "closed_at",
            "validated_at",
            "forgotten",
            "has_difference",
        ]

    def get_cashier(self, session) -> str:
        return cashier(session)

    def get_forgotten(self, session) -> bool:
        return cash.is_forgotten(session)

    def get_has_difference(self, session) -> bool:
        return session.counts.exclude(difference__isnull=True).exclude(difference=0).exists()


class CashSessionSerializer(CashSessionRowSerializer):
    counts = serializers.SerializerMethodField()
    movements = serializers.SerializerMethodField()
    other_methods = serializers.SerializerMethodField()
    blind = serializers.SerializerMethodField()

    class Meta(CashSessionRowSerializer.Meta):
        fields = [
            *CashSessionRowSerializer.Meta.fields,
            "closing_at",
            "discrepancy_reason",
            "validation_note",
            "blind",
            "counts",
            "movements",
            "other_methods",
        ]

    def get_blind(self, session) -> bool:
        return cash.blind(session)

    @extend_schema_field(CashCountSerializer(many=True))
    def get_counts(self, session):
        hidden = cash.blind(session)
        live = cash.expected(session) if session.status == CashSession.Status.OPEN else {}
        rows = []
        for count in session.counts.order_by("currency"):
            code = count.currency
            expected = count.expected if count.expected is not None else live.get(code)
            rows.append(
                {
                    "currency": code,
                    "opening_float": text(count.opening_float, code),
                    # Comptage à l'aveugle : l'attendu ne se montre qu'après le compté (7.4).
                    "expected": None if hidden or expected is None else text(expected, code),
                    "counted": None if count.counted is None else text(count.counted, code),
                    "difference": None
                    if count.difference is None
                    else text(count.difference, code),
                    "denominations": count.denominations,
                    "faces": cash.FACES.get(code, []),
                }
            )
        return rows

    @extend_schema_field(CashMovementSerializer(many=True))
    def get_movements(self, session):
        rows = session.movements.select_related("payment").order_by("created_at")
        return [
            {
                "kind": m.kind,
                "amount": text(m.amount, m.currency),
                "currency": m.currency,
                "reason": m.reason,
                "reference": m.reference,
                "payment_number": m.payment.number if m.payment_id else None,
                "created_at": m.created_at,
            }
            for m in rows
        ]

    @extend_schema_field(CashSummarySerializer(many=True))
    def get_other_methods(self, session):
        return [
            {**row, "total": text(row["total"], row["currency"])}
            for row in cash.other_methods(session)
        ]


class CashOpenInput(serializers.Serializer):
    floats = serializers.DictField(
        child=serializers.DecimalField(max_digits=18, decimal_places=4), required=False
    )
    from_previous = serializers.BooleanField(required=False, default=False)


class CashMovementInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[m.value for m in cash.MANUAL])
    amount = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    currency = serializers.CharField(max_length=3)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class CashCloseInput(serializers.Serializer):
    counted = serializers.DictField(child=serializers.DecimalField(max_digits=18, decimal_places=4))
    denominations = serializers.DictField(
        child=serializers.DictField(child=serializers.IntegerField(min_value=0, max_value=999999)),
        required=False,
    )
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class CashNoteInput(serializers.Serializer):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class CashChangeSerializer(serializers.Serializer):
    due_back = serializers.CharField()
    change = serializers.CharField()
    change_currency = serializers.CharField()
    rate = serializers.CharField()


def sessions(view):
    return CashSession.objects.filter(establishment_id=view.establishment_id).select_related(
        "register"
    )


def readable(view, session):
    """Sa propre session, ou toutes avec cash.validate."""
    if str(session.opened_by_id) == str(view.request.user.pk):
        return session
    if view.rights.has("cash.validate", view.establishment_id):
        return session
    raise CashSession.DoesNotExist


class SessionView(SocleView):
    """Lire et compter une session : avec cash.use, ou avec cash.validate seul (le comptable)."""

    def enter_establishment(self, membership, code):
        try:
            place = UUID(self.request.headers.get(ESTABLISHMENT_HEADER) or "")
        except ValueError:
            place = None
        if code == "cash.use" and place and not self.rights.has(code, place):
            if self.rights.has("cash.validate", place):
                code = "cash.validate"
        super().enter_establishment(membership, code)


@headers
class RegisterListView(SocleView):
    required = {"GET": "cash.use", "POST": "payment_method.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("all", bool)], responses=CashRegisterSerializer(many=True)
    )
    def get(self, request):
        rows = CashRegister.objects.filter(establishment_id=self.establishment_id)
        if request.query_params.get("all") not in ("1", "true"):
            rows = rows.filter(active=True)
        return Response(CashRegisterSerializer(rows.order_by("code"), many=True).data)

    @extend_schema(request=CashRegisterInput, responses={201: CashRegisterSerializer})
    def post(self, request):
        register = cash.add_register(
            establishment_id=self.establishment_id, **valid(CashRegisterInput, request)
        )
        return Response(CashRegisterSerializer(register).data, status=201)


@headers
class RegisterDetailView(SocleView):
    required = {"PATCH": "payment_method.manage"}

    @extend_schema(request=CashRegisterEdit, responses=CashRegisterSerializer)
    def patch(self, request, pk):
        CashRegister.objects.get(pk=pk, establishment_id=self.establishment_id)
        register = cash.update_register(pk, **valid(CashRegisterEdit, request, partial=True))
        return Response(CashRegisterSerializer(register).data)


@headers
class OpenSessionView(SocleView):
    required = {"POST": "cash.use"}

    @extend_schema(request=CashOpenInput, responses={201: CashSessionSerializer})
    def post(self, request, pk):
        CashRegister.objects.get(pk=pk, establishment_id=self.establishment_id)
        data = valid(CashOpenInput, request)
        session = cash.open(
            pk,
            user_id=request.user.pk,
            floats=data.get("floats"),
            from_previous=data["from_previous"],
        )
        return Response(CashSessionSerializer(session).data, status=201)


@headers
class SessionListView(SessionView):
    """Ses sessions ; toutes celles de l'établissement avec cash.validate (E54)."""

    required = {"GET": "cash.use"}

    @extend_schema(
        parameters=[OpenApiParameter("status", str)], responses=CashSessionRowSerializer(many=True)
    )
    def get(self, request):
        rows = sessions(self)
        if not self.rights.has("cash.validate", self.establishment_id):
            rows = rows.filter(opened_by=request.user)
        if request.query_params.get("status"):
            rows = rows.filter(status__in=request.query_params["status"].split(","))
        rows = rows.order_by("-opened_at")[:100]
        return Response(CashSessionRowSerializer(rows, many=True).data)


@headers
class CurrentSessionView(SocleView):
    """La session en cours du caissier connecté (ouverte ou en clôture), ou rien."""

    required = {"GET": "cash.use"}

    @extend_schema(responses={200: CashSessionSerializer, 204: None})
    def get(self, request):
        session = (
            sessions(self)
            .filter(
                opened_by=request.user,
                status__in=[CashSession.Status.OPEN, CashSession.Status.CLOSING],
            )
            .order_by("-opened_at")
            .first()
        )
        if session is None:
            return Response(status=204)  # Aucune session : le caissier doit en ouvrir une.
        return Response(CashSessionSerializer(session).data)


@headers
class SessionDetailView(SessionView):
    required = {"GET": "cash.use"}

    @extend_schema(responses=CashSessionSerializer)
    def get(self, request, pk):
        session = readable(self, sessions(self).get(pk=pk))
        return Response(CashSessionSerializer(session).data)


@headers
class SessionReportView(SessionView):
    """Rapport de caisse à imprimer et à signer (décision 0039)."""

    required = {"GET": "cash.use"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        made = cash_reports.report(readable(self, sessions(self).get(pk=pk)))
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response


@headers
class MovementView(SocleView):
    """Dépôt, retrait ou dépense de petite caisse (RG-CAI-08)."""

    required = {"POST": "cash.use"}

    @extend_schema(
        request=CashMovementInput, parameters=[KEY_HEADER], responses=CashSessionSerializer
    )
    def post(self, request, pk):
        sessions(self).get(pk=pk)
        data = valid(CashMovementInput, request)
        cash.add_movement(
            pk,
            user_id=request.user.pk,
            key=request.headers.get("Idempotency-Key", ""),
            **data,
        )
        return Response(CashSessionSerializer(sessions(self).get(pk=pk)).data)


@headers
class StartClosingView(SocleView):
    required = {"POST": "cash.use"}

    @extend_schema(request=None, responses=CashSessionSerializer)
    def post(self, request, pk):
        sessions(self).get(pk=pk)
        session = cash.start_closing(pk, user_id=request.user.pk)
        return Response(CashSessionSerializer(session).data)


@headers
class CloseSessionView(SessionView):
    required = {"POST": "cash.use"}

    @extend_schema(request=CashCloseInput, responses=CashSessionSerializer)
    def post(self, request, pk):
        sessions(self).get(pk=pk)
        data = valid(CashCloseInput, request)
        session = cash.close(
            pk,
            user_id=request.user.pk,
            counted=data["counted"],
            denominations=data.get("denominations"),
            reason=data.get("reason", ""),
        )
        return Response(CashSessionSerializer(session).data)


@headers
class ValidateSessionView(SocleView):
    required = {"POST": "cash.validate"}

    @extend_schema(request=CashNoteInput, responses=CashSessionSerializer)
    def post(self, request, pk):
        sessions(self).get(pk=pk)
        session = cash.validate(
            pk, user_id=request.user.pk, note=valid(CashNoteInput, request).get("note", "")
        )
        return Response(CashSessionSerializer(session).data)


@headers
class ForceClosingView(SocleView):
    """Session oubliée : un responsable la met en clôture d'office (7.4)."""

    required = {"POST": "cash.validate"}

    @extend_schema(request=None, responses=CashSessionSerializer)
    def post(self, request, pk):
        sessions(self).get(pk=pk)
        session = cash.start_closing(pk, user_id=request.user.pk, forced=True)
        return Response(CashSessionSerializer(session).data)


@headers
class ChangePreviewView(SocleView):
    """Monnaie à rendre, affichée au caissier avant validation (RG-DEV-04)."""

    required = {"GET": "payment.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("amount", str),
            OpenApiParameter("tendered", str),
            OpenApiParameter("currency", str),
            OpenApiParameter("change_currency", str),
        ],
        responses=CashChangeSerializer,
    )
    def get(self, request):
        params = request.query_params
        try:
            amount = Decimal(params.get("amount") or 0)
            tendered = Decimal(params.get("tendered") or 0)
        except ArithmeticError as error:
            raise serializers.ValidationError({"amount": ["Montant invalide."]}) from error
        establishment = Establishment.objects.get(pk=self.establishment_id)
        code = (params.get("currency") or establishment.main_currency or "USD").upper()
        target = (params.get("change_currency") or code).upper()
        due_back = max(tendered - amount, Decimal(0))
        rate = money.rate(code, target)
        change = due_back if target == code else money.quantize(due_back * rate, target, cash=True)
        return Response(
            {
                "due_back": text(due_back, code),
                "change": text(change, target),
                "change_currency": target,
                "rate": f"{rate.normalize():f}",
            }
        )


# Bons cadeaux (E55).


class GiftCardSerializer(serializers.ModelSerializer):
    customer_name = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()
    sale_number = serializers.CharField(source="sale_payment.number")

    class Meta:
        model = GiftCard
        fields = [
            "id",
            "code",
            "customer_id",
            "customer_name",
            "amount",
            "currency",
            "balance",
            "valid_until",
            "state",
            "sale_number",
            "created_at",
        ]

    def get_customer_name(self, card) -> str:
        return card.customer.display_name if card.customer_id else ""

    def get_balance(self, card) -> str:
        return text(gift_cards.balance(card), card.currency)

    def get_state(self, card) -> str:
        return gift_cards.state(card)

    def get_amount(self, card) -> str:
        return text(card.amount, card.currency)


class GiftUseSerializer(serializers.Serializer):
    payment_number = serializers.CharField()
    amount = serializers.CharField()
    reversed = serializers.BooleanField()
    created_at = serializers.DateTimeField()


class GiftCardDetailSerializer(GiftCardSerializer):
    uses = serializers.SerializerMethodField()

    class Meta(GiftCardSerializer.Meta):
        fields = [*GiftCardSerializer.Meta.fields, "uses"]

    @extend_schema_field(GiftUseSerializer(many=True))
    def get_uses(self, card):
        return [
            {
                "payment_number": use.payment.number,
                "amount": text(use.amount, card.currency),
                "reversed": use.payment.status == "contrepasse",
                "created_at": use.created_at,
            }
            for use in card.uses.select_related("payment").order_by("created_at")
        ]


class GiftCardInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    method_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    valid_until = serializers.DateField(required=False)
    tendered = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    change_currency = serializers.CharField(max_length=3, required=False, allow_blank=True)


@headers
class GiftCardListView(SocleView):
    required = {"GET": "gift_card.manage", "POST": "gift_card.manage"}

    @extend_schema(parameters=[OpenApiParameter("q", str)], responses=GiftCardSerializer(many=True))
    def get(self, request):
        rows = GiftCard.objects.select_related("customer", "sale_payment")
        if request.query_params.get("q"):
            rows = rows.filter(code__icontains=request.query_params["q"].strip())
        return Response(GiftCardSerializer(rows.order_by("-created_at")[:100], many=True).data)

    @extend_schema(
        request=GiftCardInput,
        parameters=[KEY_HEADER],
        responses={201: GiftCardDetailSerializer, 200: GiftCardDetailSerializer},
    )
    def post(self, request):
        data = valid(GiftCardInput, request)
        card, created = gift_cards.sell(
            establishment_id=self.establishment_id,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            customer_id=data["customer_id"],
            method_id=data["method_id"],
            amount=data["amount"],
            valid_until=data.get("valid_until"),
            tendered=data.get("tendered"),
            change_currency=data.get("change_currency") or None,
        )
        return Response(GiftCardDetailSerializer(card).data, status=201 if created else 200)


@headers
class GiftCardDetailView(SocleView):
    required = {"GET": "gift_card.manage"}

    @extend_schema(responses=GiftCardDetailSerializer)
    def get(self, request, pk):
        return Response(GiftCardDetailSerializer(GiftCard.objects.get(pk=pk)).data)


class GiftCardDocumentInput(serializers.Serializer):
    # Pour qui, de la part de qui : facultatifs, imprimés sans être conservés.
    to = serializers.CharField(max_length=80, required=False, allow_blank=True)
    sender = serializers.CharField(max_length=80, required=False, allow_blank=True)
    message = serializers.CharField(max_length=300, required=False, allow_blank=True)
    # Vide : la langue de l'acheteur.
    language = serializers.ChoiceField(choices=languages.CHOICES, required=False, allow_blank=True)


@headers
class GiftCardDocumentView(SocleView):
    """Le bon à offrir, en PDF ; en POST, pour que les noms ne passent pas dans l'adresse."""

    required = {"POST": "gift_card.manage"}

    @extend_schema(
        request=GiftCardDocumentInput, responses={(200, "application/pdf"): OpenApiTypes.BINARY}
    )
    def post(self, request, pk):
        card = GiftCard.objects.select_related("customer", "establishment").get(pk=pk)
        made = gift_cards.document(card, **valid(GiftCardDocumentInput, request))
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response


@headers
class GiftCardLookupView(SocleView):
    """Solde d'un bon par son code, pour le caissier qui l'accepte en paiement."""

    required = {"GET": "payment.create"}

    @extend_schema(
        parameters=[OpenApiParameter("code", str)],
        responses={200: GiftCardSerializer, 204: None},
    )
    def get(self, request):
        code = (request.query_params.get("code") or "").strip()
        if not code:
            return Response(status=204)
        return Response(GiftCardSerializer(gift_cards.find(code)).data)
