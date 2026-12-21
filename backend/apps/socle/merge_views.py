"""Doublons et fusion de clients : /api/v1/socle/customers/… (E42, workflow 9.6, lot L7)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .services import customers
from .views import CustomerRowSerializer, CustomerSerializer, SocleView, headers, valid


class DuplicatePairSerializer(serializers.Serializer):
    first = CustomerRowSerializer()
    second = CustomerRowSerializer()
    reasons = serializers.ListField(child=serializers.CharField())


class MergeInput(serializers.Serializer):
    keep_id = serializers.UUIDField()
    drop_id = serializers.UUIDField()
    # Champ par champ : « drop » garde la valeur de la fiche fusionnée.
    choices = serializers.DictField(
        child=serializers.ChoiceField(choices=["keep", "drop"]), required=False
    )


@headers
class DuplicateListView(SocleView):
    """Paires suggérées : même téléphone, e-mail, pièce, ou nom et date de naissance."""

    required = {"GET": "customer.merge"}

    @extend_schema(responses=DuplicatePairSerializer(many=True))
    def get(self, request):
        return Response(DuplicatePairSerializer(customers.duplicate_pairs(), many=True).data)


@headers
class MergeView(SocleView):
    required = {"POST": "customer.merge"}

    @extend_schema(request=MergeInput, responses=CustomerSerializer)
    def post(self, request):
        data = valid(MergeInput, request)
        choices = {k: v for k, v in (data.get("choices") or {}).items() if v == "drop"}
        kept = customers.merge(data["keep_id"], data["drop_id"], choices=choices)
        return Response(CustomerSerializer(self.get_customer(kept.pk)).data)
