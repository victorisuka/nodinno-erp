"""Ce qu'un terminal envoie pour chaque sorte d'opération hors ligne (9.3)."""

from rest_framework import serializers

from .models import Order, OrderLine, SyncOperation

PRICE = {"max_digits": 18, "decimal_places": 4, "min_value": 0}
Kind = SyncOperation.Kind


class Prices(serializers.DictField):
    """Prix copiés sur le terminal, par identifiant de choix."""

    child = serializers.DecimalField(**PRICE)

    def to_internal_value(self, data):
        found = super().to_internal_value(data)
        for key in found:
            serializers.UUIDField().run_validation(key)
        return found


class OpenPayload(serializers.Serializer):
    session_id = serializers.UUIDField()
    table_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    covers = serializers.IntegerField(
        min_value=1, max_value=999, required=False, allow_null=True, default=None
    )
    mode = serializers.ChoiceField(
        choices=[Order.Mode.TABLE, Order.Mode.COUNTER, Order.Mode.TAKEAWAY]
    )
    contact_name = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    contact_phone = serializers.CharField(
        max_length=30, required=False, allow_blank=True, default=""
    )
    due_time = serializers.RegexField(
        r"^([01]\d|2[0-3]):[0-5]\d$", required=False, allow_null=True, default=None
    )


class DishPayload(serializers.Serializer):
    item_id = serializers.UUIDField()
    options = Prices(required=False, default=dict)
    course = serializers.ChoiceField(
        choices=OrderLine.Course.choices, required=False, allow_blank=True, default=""
    )
    note = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    allergy = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")


class LinePayload(DishPayload):
    unit_price = serializers.DecimalField(**PRICE)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    guest = serializers.IntegerField(
        min_value=1, max_value=999, required=False, allow_null=True, default=None
    )


class MenuDishPayload(DishPayload):
    supplement = serializers.DecimalField(**PRICE)


class MenuPayload(serializers.Serializer):
    item_id = serializers.UUIDField()
    price = serializers.DecimalField(**PRICE)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    guest = serializers.IntegerField(
        min_value=1, max_value=999, required=False, allow_null=True, default=None
    )
    choices = MenuDishPayload(many=True, min_length=1, max_length=20)


class SendPayload(serializers.Serializer):
    courses = serializers.ListField(
        child=serializers.ChoiceField(choices=OrderLine.Course.choices, allow_blank=True),
        required=False,
        allow_null=True,
        default=None,
        max_length=4,
    )


class SettlePayload(serializers.Serializer):
    session_id = serializers.UUIDField()
    method_id = serializers.UUIDField()
    # Dans la devise de la commande : ce que l'appareil a demandé au client.
    total = serializers.DecimalField(**PRICE)
    # Le même montant dans la devise du moyen.
    amount = serializers.DecimalField(**PRICE)
    tip = serializers.DecimalField(**PRICE, required=False, default=0)
    tendered = serializers.DecimalField(**PRICE, required=False, allow_null=True, default=None)
    change_currency = serializers.CharField(
        max_length=3, required=False, allow_blank=True, default=""
    )
    # Reçu provisoire remis au client.
    reference = serializers.CharField(max_length=40)
    # Clé d'un encaissement commencé en ligne et resté sans réponse.
    key = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


PAYLOADS = {
    Kind.OPEN: OpenPayload,
    Kind.LINE: LinePayload,
    Kind.MENU: MenuPayload,
    Kind.SEND: SendPayload,
    Kind.SETTLE: SettlePayload,
}


def read(kind, payload) -> dict:
    serializer = PAYLOADS[kind](data=payload)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data
