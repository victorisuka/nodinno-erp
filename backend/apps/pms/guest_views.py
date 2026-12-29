"""Vigilance, objets trouvés, pré-enregistrement : /api/v1/pms/… (lot P-L10)."""

from django.utils.translation import get_language
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.core.auth_views import PublicAPIView
from apps.core.models import Establishment
from apps.socle.models import Customer
from apps.socle.services import languages

from .models import HealthNote, LostItem, PreRegistration, WatchEntry
from .reservation_views import scoped
from .services import health, lost_items, pre_registration, vigilance
from .services.registration import DOCUMENTS
from .views import PmsView, headers, valid

# Vigilance (6.9).


class WatchEntrySerializer(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = WatchEntry
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "kind",
            "reason",
            "active",
            "created_at",
            "added_by",
            "lifted_at",
            "lift_reason",
        ]

    def get_added_by(self, entry) -> str:
        user = entry.created_by
        return f"{user.first_name} {user.last_name}".strip() if user else ""


class WatchInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=WatchEntry.Kind.choices)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True)


class LiftInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class WatchDecisionInput(serializers.Serializer):
    accepted = serializers.BooleanField()
    comment = serializers.CharField(max_length=300, required=False, allow_blank=True)
    occupant_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


@headers
class WatchlistView(PmsView):
    """E82 : clients signalés, avec le motif ; chaque consultation est journalisée."""

    required = {"GET": "watchlist.view", "POST": "watchlist.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("lifted", bool)], responses=WatchEntrySerializer(many=True)
    )
    def get(self, request):
        rows = vigilance.read(
            Establishment.objects.get(pk=self.establishment_id),
            include_lifted=request.query_params.get("lifted") == "true",
        )
        return Response(WatchEntrySerializer(rows, many=True).data)

    @extend_schema(request=WatchInput, responses={201: WatchEntrySerializer})
    def post(self, request):
        data = valid(WatchInput, request)
        entry = vigilance.add(
            customer_id=data["customer_id"], kind=data["kind"], reason=data.get("reason", "")
        )
        return Response(WatchEntrySerializer(entry).data, status=201)


@headers
class WatchLiftView(PmsView):
    required = {"POST": "watchlist.manage"}

    @extend_schema(request=LiftInput, responses=WatchEntrySerializer)
    def post(self, request, pk):
        entry = vigilance.lift(pk, reason=valid(LiftInput, request).get("reason", ""))
        return Response(WatchEntrySerializer(entry).data)


@headers
class ReservationWatchView(PmsView):
    """Signalements d'une réservation, et décision d'un responsable sur l'arrivée."""

    required = {"GET": "watchlist.view", "POST": "watchlist.manage"}

    @extend_schema(responses=WatchEntrySerializer(many=True))
    def get(self, request, pk):
        reservation = scoped(self).get(pk=pk)
        rows = vigilance.read(reservation, vigilance.people_of(reservation))
        return Response(WatchEntrySerializer(rows, many=True).data)

    @extend_schema(request=WatchDecisionInput, responses={204: None})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(WatchDecisionInput, request)
        vigilance.decide(
            pk,
            accepted=data["accepted"],
            comment=data.get("comment", ""),
            occupant_ids=data.get("occupant_ids", ()),
        )
        return Response(status=204)


# Consignes de santé (7.7).


class HealthNoteSerializer(serializers.ModelSerializer):
    """Jamais le détail : il se demande note par note, et sa lecture est journalisée."""

    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = HealthNote
        fields = ["id", "customer_id", "customer_name", "instruction", "created_at", "added_by"]

    def get_added_by(self, note) -> str:
        user = note.created_by
        return f"{user.first_name} {user.last_name}".strip() if user else ""


class HealthNoteInput(serializers.Serializer):
    detail = serializers.CharField(max_length=500)
    instruction = serializers.CharField(max_length=200, required=False, allow_blank=True)
    consent = serializers.BooleanField(required=False, default=False)


class HealthDetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


@headers
class CustomerHealthView(PmsView):
    required = {"GET": "health_note.view", "POST": "health_note.manage"}

    @extend_schema(responses=HealthNoteSerializer(many=True))
    def get(self, request, pk):
        customer = Customer.objects.get(pk=pk)
        return Response(HealthNoteSerializer(health.notes([customer.pk]), many=True).data)

    @extend_schema(request=HealthNoteInput, responses={201: HealthNoteSerializer})
    def post(self, request, pk):
        note = health.add(pk, **valid(HealthNoteInput, request))
        return Response(HealthNoteSerializer(note).data, status=201)


@headers
class ReservationHealthView(PmsView):
    """Notes du client et des occupants, sans leur détail."""

    required = {"GET": "health_note.view"}

    @extend_schema(responses=HealthNoteSerializer(many=True))
    def get(self, request, pk):
        reservation = scoped(self).get(pk=pk)
        return Response(HealthNoteSerializer(health.of_reservation(reservation), many=True).data)


@headers
class HealthNoteView(PmsView):
    required = {"DELETE": "health_note.manage"}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        health.remove(pk)
        return Response(status=204)


@headers
class RevealHealthView(PmsView):
    """Un POST : chaque lecture écrit au journal, et rien ne la rejoue en arrière-plan."""

    required = {"POST": "health_note.view"}

    @extend_schema(request=None, responses=HealthDetailSerializer)
    def post(self, request, pk):
        response = Response({"detail": health.reveal(pk)})
        response["Cache-Control"] = "no-store"
        return response


# Objets trouvés (7.8).


class LostItemSerializer(serializers.ModelSerializer):
    room_number = serializers.CharField(source="room.number", default=None)
    reservation_id = serializers.UUIDField(allow_null=True)
    reservation_number = serializers.CharField(source="reservation.number", default=None)
    guest_name = serializers.CharField(source="reservation.customer.display_name", default=None)

    class Meta:
        model = LostItem
        fields = [
            "id",
            "found_on",
            "place",
            "room_number",
            "description",
            "storage",
            "status",
            "reservation_id",
            "reservation_number",
            "guest_name",
            "closed_at",
            "returned_to",
            "document_type",
            "document_ending",
            "closing_note",
        ]


class LostItemReceiptSerializer(serializers.ModelSerializer):
    """Réponse à qui signale : sans le client, que le ménage ne voit pas (RG-HSK-04)."""

    class Meta:
        model = LostItem
        fields = ["id", "found_on", "place", "description", "storage", "status"]


class LostItemInput(serializers.Serializer):
    description = serializers.CharField(max_length=500)
    place = serializers.CharField(max_length=150, required=False, allow_blank=True)
    room_id = serializers.UUIDField(required=False, allow_null=True)
    found_on = serializers.DateField(required=False, allow_null=True)
    storage = serializers.CharField(max_length=150, required=False, allow_blank=True)


class GiveBackInput(serializers.Serializer):
    returned_to = serializers.CharField(max_length=200)
    document_type = serializers.ChoiceField(choices=DOCUMENTS)
    document_ending = serializers.CharField(max_length=4, required=False, allow_blank=True)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class DiscardInput(serializers.Serializer):
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


def _items(view):
    return LostItem.objects.filter(establishment_id=view.establishment_id).select_related(
        "room", "reservation__customer"
    )


@headers
class LostItemListView(PmsView):
    required = {"GET": "lost_item.view", "POST": "lost_item.report"}

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("q", str),
            OpenApiParameter("reservation", str),
        ],
        responses=LostItemSerializer(many=True),
    )
    def get(self, request):
        params, rows = request.query_params, _items(self)
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("q"):
            rows = rows.filter(description__icontains=params["q"].strip())
        if params.get("reservation"):
            rows = rows.filter(reservation_id=params["reservation"])
        rows = rows.order_by("-found_on", "-created_at")[:200]
        return Response(LostItemSerializer(rows, many=True).data)

    @extend_schema(request=LostItemInput, responses={201: LostItemReceiptSerializer})
    def post(self, request):
        item = lost_items.register(
            establishment_id=self.establishment_id, **valid(LostItemInput, request)
        )
        return Response(LostItemReceiptSerializer(item).data, status=201)


@headers
class LostItemReturnView(PmsView):
    required = {"POST": "lost_item.manage"}

    @extend_schema(request=GiveBackInput, responses=LostItemSerializer)
    def post(self, request, pk):
        _items(self).get(pk=pk)
        lost_items.give_back(pk, **valid(GiveBackInput, request))
        return Response(LostItemSerializer(_items(self).get(pk=pk)).data)


@headers
class LostItemDiscardView(PmsView):
    required = {"POST": "lost_item.manage"}

    @extend_schema(request=DiscardInput, responses=LostItemSerializer)
    def post(self, request, pk):
        _items(self).get(pk=pk)
        lost_items.discard(pk, note=valid(DiscardInput, request).get("note", ""))
        return Response(LostItemSerializer(_items(self).get(pk=pk)).data)


# Pré-enregistrement (6.10).


class SendLinkInput(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True)
    # Vide : la langue du client.
    language = serializers.ChoiceField(choices=languages.CHOICES, required=False, allow_blank=True)


class SentLinkSerializer(serializers.Serializer):
    url = serializers.CharField()
    email = serializers.CharField()
    expires_at = serializers.DateTimeField()


class PreRegistrationChoiceSerializer(serializers.Serializer):
    contact_id = serializers.UUIDField()
    channel = serializers.CharField()
    label = serializers.CharField(help_text="Contact masqué.")


class PreRegistrationConsentSerializer(serializers.Serializer):
    purpose = serializers.CharField()
    text_id = serializers.UUIDField()
    body = serializers.CharField()
    choices = PreRegistrationChoiceSerializer(many=True)


class PreRegistrationWishSerializer(serializers.Serializer):
    code = serializers.CharField()
    family = serializers.CharField()
    label = serializers.CharField()


class PreRegistrationWishesSerializer(serializers.Serializer):
    preferences = PreRegistrationWishSerializer(many=True)
    birthday = serializers.BooleanField(help_text="Le client peut donner son anniversaire.")


class PublicPreRegistrationSerializer(serializers.Serializer):
    hotel = serializers.CharField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    room_type = serializers.CharField()
    submitted = serializers.BooleanField()
    consents = PreRegistrationConsentSerializer(many=True)
    wishes = PreRegistrationWishesSerializer(allow_null=True)


class PreRegistrationForm(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    birth_date = serializers.DateField(required=False, allow_null=True)
    nationality = serializers.RegexField(r"^[A-Za-z]{2}$", required=False, allow_blank=True)
    document_type = serializers.ChoiceField(choices=DOCUMENTS)
    document_number = serializers.CharField(max_length=50)
    document_valid_until = serializers.DateField(required=False, allow_null=True)
    document_country = serializers.RegexField(r"^[A-Za-z]{2}$", required=False, allow_blank=True)
    arrival_time = serializers.TimeField(required=False, allow_null=True)
    preferences = serializers.CharField(max_length=500, required=False, allow_blank=True)


class PreRegistrationAnswer(serializers.Serializer):
    contact_id = serializers.UUIDField()
    text_id = serializers.UUIDField()
    channel = serializers.CharField(max_length=20)
    decision = serializers.ChoiceField(choices=["accord", "refus"])


class PreRegistrationBirthday(serializers.Serializer):
    """Jour et mois, sans l'année : elle n'est pas demandée."""

    day = serializers.IntegerField(min_value=1, max_value=31)
    month = serializers.IntegerField(min_value=1, max_value=12)


class PreRegistrationInput(PreRegistrationForm):
    # Sans réponse, rien n'est enregistré : le silence vaut refus.
    consents = PreRegistrationAnswer(many=True, required=False, max_length=60)
    wishes = serializers.ListField(
        child=serializers.CharField(max_length=40), required=False, max_length=60
    )
    birthday = PreRegistrationBirthday(required=False, allow_null=True)


class ReviewSerializer(PreRegistrationForm):
    current_name = serializers.CharField()


class ApproveInput(serializers.Serializer):
    force = serializers.BooleanField(required=False, default=False)


class RejectInput(serializers.Serializer):
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class PublicPreRegistrationView(PublicAPIView):
    """Page du client, sans session : son jeton n'ouvre que sa réservation. `Accept-Language`,
    choisi par la page, donne la langue du type de chambre et des erreurs de saisie."""

    @extend_schema(responses=PublicPreRegistrationSerializer)
    def get(self, request, token):
        view = pre_registration.public_view(token, languages.code(get_language()))
        return Response(PublicPreRegistrationSerializer(view).data)

    @extend_schema(request=PreRegistrationInput, responses={204: None})
    def post(self, request, token):
        pre_registration.submit(token, valid(PreRegistrationInput, request))
        return Response(status=204)


@headers
class SendPreRegistrationView(PmsView):
    """Envoie le lien ; l'adresse n'est renvoyée qu'ici, une seule fois."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=SendLinkInput, responses={201: SentLinkSerializer})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        row, url = pre_registration.send(pk, **valid(SendLinkInput, request))
        body = {"url": url, "email": row.email, "expires_at": row.expires_at}
        return Response(SentLinkSerializer(body).data, status=201)


class _ReviewBase(PmsView):
    """La saisie contient une pièce d'identité : il faut aussi `customer.sensitive`."""

    def row(self, pk) -> PreRegistration:
        found = PreRegistration.objects.select_related("reservation__customer").get(
            pk=pk, reservation__establishment_id=self.establishment_id
        )
        if not self.rights.has("customer.sensitive", self.establishment_id):
            raise PermissionDenied
        return found


@headers
class ReviewPreRegistrationView(_ReviewBase):
    required = {"GET": "stay.check_in"}

    @extend_schema(responses=ReviewSerializer)
    def get(self, request, pk):
        found = self.row(pk)
        data = pre_registration.review(pk)
        return Response({**data, "current_name": found.reservation.customer.display_name})


@headers
class ApprovePreRegistrationView(_ReviewBase):
    required = {"POST": "stay.check_in"}

    @extend_schema(request=ApproveInput, responses={204: None})
    def post(self, request, pk):
        self.row(pk)
        pre_registration.approve(pk, force=valid(ApproveInput, request)["force"])
        return Response(status=204)


@headers
class RejectPreRegistrationView(_ReviewBase):
    required = {"POST": "stay.check_in"}

    @extend_schema(request=RejectInput, responses={204: None})
    def post(self, request, pk):
        self.row(pk)
        pre_registration.reject(pk, note=valid(RejectInput, request).get("note", ""))
        return Response(status=204)
