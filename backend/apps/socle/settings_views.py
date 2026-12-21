"""Devises, taux de change et taxes : /api/v1/socle/… (spécifications du Socle, 4 et 11.1).

Paramétrage commun à toute l'organisation : tax.manage et currency.manage ne valent que
détenues sur toute l'organisation (RG-ROL-05).
"""

from decimal import Decimal

from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from .models import Currency, Customer, ExchangeRate, SalesFamily, Tax, TaxExemption
from .services import money, profiles, taxes
from .views import SocleView, headers, valid


class CurrencySerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = [
            "id",
            "code",
            "name",
            "symbol",
            "decimals",
            "rounding",
            "cash_increment",
            "locked",
        ]


class CurrencyInput(serializers.Serializer):
    code = serializers.CharField(max_length=3)
    name = serializers.CharField(max_length=60)
    symbol = serializers.CharField(max_length=8, required=False, allow_blank=True)
    decimals = serializers.IntegerField(min_value=0, max_value=4, required=False)
    rounding = serializers.ChoiceField(choices=Currency.Rounding.choices, required=False)
    cash_increment = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
        min_value=Decimal("0.0001"),
    )


class CurrencyEdit(serializers.Serializer):
    name = serializers.CharField(max_length=60, required=False)
    symbol = serializers.CharField(max_length=8, required=False, allow_blank=True)
    decimals = serializers.IntegerField(min_value=0, max_value=4, required=False)
    rounding = serializers.ChoiceField(choices=Currency.Rounding.choices, required=False)
    cash_increment = serializers.DecimalField(
        max_digits=18,
        decimal_places=4,
        required=False,
        allow_null=True,
        min_value=Decimal("0.0001"),
    )


class RateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExchangeRate
        fields = ["id", "source", "target", "rate", "valid_at", "created_at"]


class RateInput(serializers.Serializer):
    source = serializers.CharField(max_length=3)
    target = serializers.CharField(max_length=3)
    rate = serializers.DecimalField(max_digits=20, decimal_places=8)
    valid_at = serializers.DateTimeField(required=False)


class FamilySerializer(serializers.ModelSerializer):
    class Meta:
        model = SalesFamily
        fields = ["id", "code", "name"]


class FamilyInput(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)


class TaxRateSerializer(serializers.Serializer):
    value = serializers.DecimalField(max_digits=18, decimal_places=4)
    currency = serializers.CharField()
    valid_from = serializers.DateField()
    valid_to = serializers.DateField(allow_null=True)


class TaxSerializer(serializers.ModelSerializer):
    families = serializers.ListField(child=serializers.CharField())
    rates = serializers.SerializerMethodField()
    establishment_ids = serializers.SerializerMethodField()
    current = serializers.SerializerMethodField()

    class Meta:
        model = Tax
        fields = [
            "id",
            "code",
            "name",
            "kind",
            "mode",
            "sequence",
            "compound",
            "families",
            "establishment_ids",
            "closed_on",
            "current",
            "rates",
        ]

    @extend_schema_field(TaxRateSerializer(many=True))
    def get_rates(self, tax):
        rows = tax.rates.order_by("-valid_from")
        return TaxRateSerializer(rows, many=True).data

    def get_establishment_ids(self, tax) -> list[str]:
        return [str(i) for i in tax.establishments.values_list("establishment_id", flat=True)]

    def get_current(self, tax) -> str | None:
        today = timezone.localdate()
        for rate in tax.rates.order_by("-valid_from"):
            if rate.valid_from <= today and (rate.valid_to is None or rate.valid_to > today):
                return str(rate.value)
        return None


class TaxInput(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    kind = serializers.ChoiceField(choices=Tax.Kind.choices)
    mode = serializers.ChoiceField(choices=Tax.Mode.choices)
    value = serializers.DecimalField(max_digits=18, decimal_places=4)
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    valid_from = serializers.DateField(required=False)
    sequence = serializers.IntegerField(min_value=0, max_value=999, required=False)
    compound = serializers.BooleanField(required=False)
    families = serializers.ListField(child=serializers.CharField(), required=False)
    establishment_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class TaxEdit(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    sequence = serializers.IntegerField(min_value=0, max_value=999, required=False)
    families = serializers.ListField(child=serializers.CharField(), required=False)
    establishment_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class NewRateInput(serializers.Serializer):
    value = serializers.DecimalField(max_digits=18, decimal_places=4)
    valid_from = serializers.DateField()
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)


class CloseInput(serializers.Serializer):
    on = serializers.DateField(required=False)


class LineInput(serializers.Serializer):
    label = serializers.CharField(required=False, allow_blank=True)
    family = serializers.CharField(required=False, allow_blank=True)
    quantity = serializers.DecimalField(max_digits=18, decimal_places=4)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=4)
    discount_percent = serializers.DecimalField(
        max_digits=7, decimal_places=4, required=False, default=Decimal(0)
    )
    discount_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, default=Decimal(0)
    )


class CalculationInput(serializers.Serializer):
    currency = serializers.CharField(max_length=3)
    on_date = serializers.DateField(required=False)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    lines = LineInput(many=True)


class LineTaxSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    mode = serializers.CharField()
    rate = serializers.DecimalField(max_digits=18, decimal_places=4)
    amount = serializers.CharField()


class LineResultSerializer(serializers.Serializer):
    label = serializers.CharField()
    family = serializers.CharField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=4)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=4)
    discount = serializers.CharField()
    total_ht = serializers.CharField()
    taxes = LineTaxSerializer(many=True)
    total = serializers.CharField()


class TaxTotalSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    rate = serializers.DecimalField(max_digits=18, decimal_places=4)
    base = serializers.CharField()
    amount = serializers.CharField()


class CalculationSerializer(serializers.Serializer):
    currency = serializers.CharField()
    date = serializers.DateField()
    lines = LineResultSerializer(many=True)
    taxes = TaxTotalSerializer(many=True)
    total_ht = serializers.CharField()
    total_tax = serializers.CharField()
    total = serializers.CharField()


class ProfileSerializer(serializers.Serializer):
    currencies = serializers.ListField(child=serializers.CharField())
    families = serializers.ListField(child=serializers.CharField())
    taxes = serializers.ListField(child=serializers.CharField())


class ExemptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxExemption
        fields = ["id", "tax_id", "reason", "reference", "valid_from", "valid_to"]


class ExemptionInput(serializers.Serializer):
    tax_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=200)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    valid_from = serializers.DateField(required=False)
    valid_to = serializers.DateField(required=False, allow_null=True)


class ConversionInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    source = serializers.CharField(max_length=3)
    target = serializers.CharField(max_length=3)
    at = serializers.DateTimeField(required=False)


class ConversionSerializer(serializers.Serializer):
    amount = serializers.CharField()
    currency = serializers.CharField()
    rate = serializers.DecimalField(max_digits=24, decimal_places=10)


def taxes_data():
    rows = Tax.objects.order_by("sequence", "code").prefetch_related("rates", "establishments")
    return TaxSerializer(rows, many=True).data


@headers
class CurrencyListView(SocleView):
    required = {"GET": "currency.manage", "POST": "currency.manage"}

    @extend_schema(responses=CurrencySerializer(many=True))
    def get(self, request):
        return Response(CurrencySerializer(Currency.objects.order_by("code"), many=True).data)

    @extend_schema(request=CurrencyInput, responses={201: CurrencySerializer})
    def post(self, request):
        unit = money.add_currency(**valid(CurrencyInput, request))
        return Response(CurrencySerializer(unit).data, status=201)


@headers
class CurrencyDetailView(SocleView):
    required = {"PATCH": "currency.manage"}

    @extend_schema(request=CurrencyEdit, responses=CurrencySerializer)
    def patch(self, request, pk):
        unit = money.update_currency(pk, **valid(CurrencyEdit, request))
        return Response(CurrencySerializer(unit).data)


@headers
class RateListView(SocleView):
    required = {"GET": "currency.manage", "POST": "currency.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("pair", str, description="par exemple USD/CDF")],
        responses=RateSerializer(many=True),
    )
    def get(self, request):
        rows = ExchangeRate.objects.order_by("-valid_at", "id")
        pair = request.query_params.get("pair", "")
        if "/" in pair:
            source, target = pair.upper().split("/", 1)
            rows = rows.filter(source=source, target=target)
        return Response(RateSerializer(rows[:200], many=True).data)

    @extend_schema(request=RateInput, responses={201: RateSerializer})
    def post(self, request):
        row = money.add_rate(**valid(RateInput, request))
        return Response(RateSerializer(row).data, status=201)


@headers
class ConversionView(SocleView):
    """Aperçu d'une conversion avec le taux daté (service convertir, 11.2)."""

    required = {"POST": "currency.manage"}

    @extend_schema(request=ConversionInput, responses=ConversionSerializer)
    def post(self, request):
        data = valid(ConversionInput, request)
        result = money.convert(data["amount"], data["source"], data["target"], data.get("at"))
        return Response(ConversionSerializer(result).data)


@headers
class FamilyListView(SocleView):
    # La liste sert aussi à saisir les lignes de facture : lisible avec invoice.view.
    required = {"GET": "invoice.view", "POST": "tax.manage"}

    @extend_schema(responses=FamilySerializer(many=True))
    def get(self, request):
        return Response(FamilySerializer(SalesFamily.objects.order_by("code"), many=True).data)

    @extend_schema(request=FamilyInput, responses={201: FamilySerializer})
    def post(self, request):
        family = taxes.add_family(**valid(FamilyInput, request))
        return Response(FamilySerializer(family).data, status=201)


@headers
class TaxListView(SocleView):
    required = {"GET": "tax.manage", "POST": "tax.manage"}

    @extend_schema(responses=TaxSerializer(many=True))
    def get(self, request):
        return Response(taxes_data())

    @extend_schema(request=TaxInput, responses={201: TaxSerializer})
    def post(self, request):
        tax = taxes.create_tax(**valid(TaxInput, request))
        return Response(TaxSerializer(tax).data, status=201)


@headers
class TaxDetailView(SocleView):
    required = {"GET": "tax.manage", "PATCH": "tax.manage"}

    @extend_schema(responses=TaxSerializer)
    def get(self, request, pk):
        return Response(TaxSerializer(Tax.objects.get(pk=pk)).data)

    @extend_schema(request=TaxEdit, responses=TaxSerializer)
    def patch(self, request, pk):
        tax = taxes.update_tax(pk, **valid(TaxEdit, request))
        return Response(TaxSerializer(tax).data)


@headers
class TaxRateView(SocleView):
    """Nouveau taux à une date : l'ancien reste pour les pièces déjà émises (RG-TAX-02)."""

    required = {"POST": "tax.manage"}

    @extend_schema(request=NewRateInput, responses=TaxSerializer)
    def post(self, request, pk):
        taxes.change_rate(pk, **valid(NewRateInput, request))
        return Response(TaxSerializer(Tax.objects.get(pk=pk)).data)


@headers
class TaxCloseView(SocleView):
    required = {"POST": "tax.manage"}

    @extend_schema(request=CloseInput, responses=TaxSerializer)
    def post(self, request, pk):
        tax = taxes.close_tax(pk, **valid(CloseInput, request))
        return Response(TaxSerializer(tax).data)


@headers
class CalculationView(SocleView):
    """Simulation d'un panier dans l'établissement de l'en-tête (service calculer_taxes)."""

    required = {"POST": "tax.manage"}

    @extend_schema(request=CalculationInput, responses=CalculationSerializer)
    def post(self, request):
        data = valid(CalculationInput, request)
        lines = [taxes.Line(**dict(line)) for line in data["lines"]]
        result = taxes.calculate(
            lines,
            establishment_id=self.establishment_id,
            currency=data["currency"],
            on_date=data.get("on_date"),
            customer_id=data.get("customer_id"),
        )
        return Response(CalculationSerializer(result).data)


@headers
class CountryProfileView(SocleView):
    """Remplit devises, familles et taxes du profil du pays de l'organisation (S9)."""

    required = {"POST": "tax.manage"}

    @extend_schema(request=None, responses=ProfileSerializer)
    def post(self, request):
        return Response(ProfileSerializer(profiles.apply_profile()).data)


@headers
class ExemptionListView(SocleView):
    required = {"GET": "tax.manage", "POST": "tax.manage"}

    @extend_schema(responses=ExemptionSerializer(many=True))
    def get(self, request, pk):
        rows = TaxExemption.objects.filter(customer_id=pk).order_by("-valid_from")
        if not rows.exists():
            Customer.objects.get(pk=pk)
        return Response(ExemptionSerializer(rows, many=True).data)

    @extend_schema(request=ExemptionInput, responses={201: ExemptionSerializer})
    def post(self, request, pk):
        Customer.objects.get(pk=pk)
        exemption = taxes.add_exemption(customer_id=pk, **valid(ExemptionInput, request))
        return Response(ExemptionSerializer(exemption).data, status=201)


@headers
class ExemptionEndView(SocleView):
    required = {"POST": "tax.manage"}

    @extend_schema(request=CloseInput, responses=ExemptionSerializer)
    def post(self, request, pk):
        exemption = taxes.end_exemption(pk, **valid(CloseInput, request))
        return Response(ExemptionSerializer(exemption).data)
