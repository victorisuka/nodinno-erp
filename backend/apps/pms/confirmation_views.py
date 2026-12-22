"""Confirmation de réservation : /api/v1/pms/… (spécifications du PMS, 6.2)."""

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import files
from apps.socle.services import customers, languages

from .models import Confirmation, ReservationGroup
from .reservation_views import scoped
from .services import confirmations
from .views import PmsView, headers, valid


class ConfirmationSerializer(serializers.ModelSerializer):
    with_prices = serializers.SerializerMethodField()
    language = serializers.SerializerMethodField()
    current = serializers.SerializerMethodField()

    class Meta:
        model = Confirmation
        fields = [
            "id",
            "created_at",
            "email",
            "status",
            "attempts",
            "next_attempt_at",
            "sent_at",
            "with_prices",
            "language",
            "current",
        ]

    def get_with_prices(self, row) -> bool:
        return row.content["prices"] is not None

    def get_language(self, row) -> str:
        return confirmations.language_of(row)

    def get_current(self, row) -> bool:
        """Faux : la réservation ou le groupe a changé depuis ce document."""
        return confirmations.is_current(row, self.context.get("contents"))


class ConfirmationsSerializer(serializers.Serializer):
    default_email = serializers.CharField()
    default_prices = serializers.BooleanField()
    default_language = serializers.CharField()
    rows = ConfirmationSerializer(many=True)


class ConfirmationInput(serializers.Serializer):
    send = serializers.BooleanField(required=False, default=False)
    # Vide : la langue du client.
    language = serializers.ChoiceField(
        choices=languages.CHOICES, required=False, allow_blank=True, default=""
    )
    email = serializers.EmailField(required=False, allow_blank=True)
    show_prices = serializers.BooleanField(required=False, allow_null=True, default=None)


def _rows(view):
    return Confirmation.objects.filter(
        Q(reservation__establishment_id=view.establishment_id)
        | Q(group__establishment_id=view.establishment_id)
    ).select_related("reservation__establishment", "group__establishment", "document")


@headers
class ConfirmationListView(PmsView):
    """Documents et envois ; POST produit le document, et l'envoie si demandé."""

    required = {"GET": "reservation.view", "POST": "reservation.edit"}

    @extend_schema(responses=ConfirmationsSerializer)
    def get(self, request, pk):
        reservation = scoped(self).get(pk=pk)
        body = {
            "default_email": customers.email_of(reservation.customer),
            "default_prices": not confirmations.hides_prices(reservation),
            "default_language": languages.of(reservation.customer, reservation.establishment),
            "rows": _rows(self).filter(reservation=reservation).order_by("-created_at")[:20],
        }
        return Response(ConfirmationsSerializer(body, context={"contents": {}}).data)

    @extend_schema(request=ConfirmationInput, responses={201: ConfirmationSerializer})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ConfirmationInput, request)
        options = {"show_prices": data["show_prices"], "language": data["language"]}
        if data["send"]:
            row = confirmations.send(pk, email=data.get("email", ""), **options)
        else:
            row = confirmations.produce(pk, **options)
        return Response(ConfirmationSerializer(row).data, status=201)


@headers
class GroupConfirmationListView(PmsView):
    """Un seul document pour tout le groupe, envoyé au responsable (6.8)."""

    required = {"GET": "reservation.view", "POST": "reservation.edit"}

    def group(self, pk) -> ReservationGroup:
        return ReservationGroup.objects.select_related("leader").get(
            pk=pk, establishment_id=self.establishment_id
        )

    @extend_schema(responses=ConfirmationsSerializer)
    def get(self, request, pk):
        group = self.group(pk)
        body = {
            "default_email": customers.email_of(group.leader),
            "default_prices": not confirmations.group_hides_prices(group),
            "default_language": languages.of(group.leader, group.establishment),
            "rows": _rows(self).filter(group=group).order_by("-created_at")[:20],
        }
        return Response(ConfirmationsSerializer(body, context={"contents": {}}).data)

    @extend_schema(request=ConfirmationInput, responses={201: ConfirmationSerializer})
    def post(self, request, pk):
        self.group(pk)
        data = valid(ConfirmationInput, request)
        options = {"show_prices": data["show_prices"], "language": data["language"]}
        if data["send"]:
            row = confirmations.send_group(pk, email=data.get("email", ""), **options)
        else:
            row = confirmations.produce_group(pk, **options)
        return Response(ConfirmationSerializer(row).data, status=201)


@headers
class ConfirmationPdfView(PmsView):
    """Le fichier conservé, tel qu'il a été envoyé."""

    required = {"GET": "reservation.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        document = _rows(self).get(pk=pk).document
        response = HttpResponse(files.read(document), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{document.name}"'
        return response


@headers
class ConfirmationRetryView(PmsView):
    required = {"POST": "reservation.edit"}

    @extend_schema(request=None, responses=ConfirmationSerializer)
    def post(self, request, pk):
        _rows(self).get(pk=pk)
        return Response(ConfirmationSerializer(confirmations.retry(pk)).data)
