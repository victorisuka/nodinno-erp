"""Fiche d'exécution, équipes et jour J : /api/v1/events/… (10.1, 12.6, E204 et E205).

Aucune de ces réponses ne porte un prix, sauf le bloc « facturation » d'une fiche, réservé à qui
tient le compte.
"""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from .account_views import BILL, EventPresentInput, end_of
from .models import Booking, Layout, Sheet, SheetItem, Space, Team
from .quote_views import quantity_field
from .services import account, common, quotes, running, sheet_documents, sheets, tabs
from .views import (
    EventPersonSerializer,
    EventsView,
    EventVersionInput,
    LocalMoment,
    asked,
    headers,
    money_in,
    sent,
    valid,
)

VIEW, EDIT, EXECUTE = "event_sheet.view", "event_sheet.edit", "event_sheet.execute"
ENTRY_KINDS = [
    ("allergie", "Allergie"),
    ("personnes", "Personnes"),
    ("espace", "Espace"),
    ("prestation", "Prestation"),
    ("materiel", "Matériel"),
    ("chambres", "Chambres"),
    ("personnel", "Personnel demandé"),
    ("consigne", "Consigne"),
    ("etape", "Étape"),
]
CHANGES = [("ajoutee", "Ajoutée"), ("retiree", "Retirée"), ("changee", "Changée")]


def full_name(user) -> str:
    return f"{user.first_name} {user.last_name}".strip() if user else ""


class PersonNameSerializer(EventPersonSerializer):
    id = serializers.UUIDField(source="pk")
    name = serializers.SerializerMethodField()

    def get_name(self, user) -> str:
        return full_name(user)


# Équipes.


class EventTeamSerializer(serializers.Serializer):
    team = serializers.ChoiceField(choices=Team.choices)
    members = PersonNameSerializer(many=True)


class EventTeamsSerializer(serializers.Serializer):
    teams = EventTeamSerializer(many=True)
    people = PersonNameSerializer(many=True, help_text="Personnes qui peuvent lire une fiche")


class EventTeamInput(serializers.Serializer):
    team = serializers.ChoiceField(choices=Team.choices)
    user_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200)


# Fiche.


class StepDoneSerializer(serializers.Serializer):
    at = LocalMoment(source="created_at")
    by = serializers.SerializerMethodField()

    def get_by(self, row) -> str:
        return full_name(row.done_by)


class SheetEntrySerializer(serializers.Serializer):
    """Ligne d'une fiche ; chaque nature remplit les champs qui la concernent."""

    kind = serializers.ChoiceField(choices=ENTRY_KINDS)
    key = serializers.CharField()
    team = serializers.CharField(allow_blank=True, help_text="Vide : toutes les équipes")
    label = serializers.CharField(allow_blank=True)
    quantity = serializers.CharField(allow_null=True)
    space = serializers.CharField(allow_blank=True)
    space_id = serializers.UUIDField(allow_null=True)
    layout = serializers.ChoiceField(choices=Layout.choices, allow_blank=True)
    starts_at = serializers.CharField(allow_null=True)
    ends_at = serializers.CharField(allow_null=True)
    held_from = serializers.CharField(allow_null=True, help_text="Début du montage")
    held_to = serializers.CharField(allow_null=True, help_text="Fin du démontage")
    on_date = serializers.DateField(allow_null=True)
    to_date = serializers.DateField(allow_null=True)
    done = StepDoneSerializer(allow_null=True, default=None)


class SheetChangeSerializer(serializers.Serializer):
    change = serializers.ChoiceField(choices=CHANGES)
    before = SheetEntrySerializer(allow_null=True)
    after = SheetEntrySerializer(allow_null=True)


class SheetAckSerializer(serializers.Serializer):
    by = serializers.SerializerMethodField()
    at = LocalMoment(source="created_at")

    def get_by(self, row) -> str:
        return full_name(row.read_by)


class SheetPartSerializer(serializers.Serializer):
    team = serializers.ChoiceField(choices=Team.choices)
    entries = SheetEntrySerializer(many=True)
    changes = SheetChangeSerializer(
        many=True, help_text="Depuis la dernière version que l'équipe a confirmée"
    )
    number = serializers.IntegerField(help_text="Version à confirmer")
    members = PersonNameSerializer(many=True)
    acks = SheetAckSerializer(many=True)
    mine = serializers.SerializerMethodField(help_text="La personne est de cette équipe")
    read = serializers.SerializerMethodField(help_text="Elle a déjà confirmé cette version")

    def get_mine(self, row) -> bool:
        return row["team"] in self.context["mine"]

    def get_read(self, row) -> bool:
        return any(ack.read_by_id == self.context["user_id"] for ack in row["acks"])


class SheetItemSerializer(serializers.Serializer):
    key = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=SheetItem.Kind.choices)
    team = serializers.CharField(allow_blank=True)
    starts_at = LocalMoment(allow_null=True)
    ends_at = LocalMoment(allow_null=True)
    label = serializers.CharField(allow_blank=True)
    guests = serializers.IntegerField(allow_null=True)


class DraftPartSerializer(serializers.Serializer):
    team = serializers.ChoiceField(choices=Team.choices)
    entries = SheetEntrySerializer(many=True)


class SheetDraftSerializer(serializers.Serializer):
    number = serializers.IntegerField(source="sheet.number")
    version = serializers.IntegerField(source="sheet.version")
    items = SheetItemSerializer(many=True)
    facts = serializers.SerializerMethodField(help_text="Ce qui vient du dossier, par équipe")
    teams = serializers.ListField(
        child=serializers.ChoiceField(choices=Team.choices),
        help_text="Équipes que la diffusion prévient",
    )

    @extend_schema_field(DraftPartSerializer(many=True))
    def get_facts(self, data):
        rows = [{"team": team, "entries": found} for team, found in data["facts"].items()]
        return DraftPartSerializer(rows, many=True, context=self.context).data


class SheetBillingSerializer(serializers.Serializer):
    currency = serializers.CharField()
    total = serializers.CharField()
    paid = serializers.CharField()
    left = serializers.CharField()


class EventSheetSerializer(serializers.Serializer):
    """En-tête du dossier, partie de chaque équipe lisible par la personne, brouillon (E204)."""

    booking_id = serializers.UUIDField(source="booking.pk")
    booking_number = serializers.CharField(source="booking.number")
    title = serializers.CharField(source="booking.title")
    type = serializers.ChoiceField(choices=Booking.Type.choices, source="booking.type")
    status = serializers.ChoiceField(choices=Booking.Status.choices, source="booking.status")
    starts_on = serializers.DateField(source="booking.starts_on")
    ends_on = serializers.DateField(source="booking.ends_on")
    customer = serializers.CharField(source="booking.customer.display_name")
    contact_name = serializers.CharField(source="booking.contact_name", allow_blank=True)
    contact_phone = serializers.CharField(source="booking.contact_phone", allow_blank=True)
    owner = serializers.SerializerMethodField(help_text="Commercial qui suit le dossier")
    number = serializers.IntegerField(
        source="sheet.number", default=None, allow_null=True, help_text="Vide : jamais diffusée"
    )
    published_at = LocalMoment(source="sheet.published_at", default=None, allow_null=True)
    published_by = serializers.SerializerMethodField()
    stale = serializers.BooleanField(help_text="Le dossier a changé depuis la diffusion")
    parts = SheetPartSerializer(many=True)
    draft = SheetDraftSerializer(allow_null=True)
    can_prepare = serializers.BooleanField(help_text="Le devis est accepté, l'événement ouvert")
    allergy_days = serializers.IntegerField(help_text="Délai d'effacement des allergies")
    billing = SheetBillingSerializer(allow_null=True)

    def get_owner(self, data) -> str:
        return full_name(data["booking"].owner)

    def get_published_by(self, data) -> str:
        return full_name(data["sheet"].published_by) if data["sheet"] else ""


class SheetItemInput(serializers.Serializer):
    key = serializers.UUIDField(required=False, allow_null=True)
    kind = serializers.ChoiceField(choices=SheetItem.Kind.choices)
    team = serializers.ChoiceField(choices=Team.choices, required=False, allow_blank=True)
    starts_at = LocalMoment(required=False, allow_null=True)
    ends_at = LocalMoment(required=False, allow_null=True, help_text="Personnel demandé")
    label = serializers.CharField(max_length=500, allow_blank=True)
    guests = serializers.IntegerField(
        min_value=1, max_value=100_000, required=False, allow_null=True
    )


class SheetSaveInput(EventVersionInput):
    items = SheetItemInput(many=True, max_length=200)


class SheetAcknowledgeInput(serializers.Serializer):
    number = serializers.IntegerField(help_text="Version affichée")
    team = serializers.ChoiceField(choices=Team.choices)


class SheetStepInput(serializers.Serializer):
    key = serializers.UUIDField()
    done = serializers.BooleanField()


class SheetPdfFilter(serializers.Serializer):
    team = serializers.ChoiceField(choices=Team.choices)


class SheetVersionFilter(serializers.Serializer):
    version = serializers.IntegerField()


class SheetRowSerializer(serializers.Serializer):
    booking_id = serializers.UUIDField(source="booking.pk")
    booking_number = serializers.CharField(source="booking.number")
    title = serializers.CharField(source="booking.title")
    type = serializers.ChoiceField(choices=Booking.Type.choices, source="booking.type")
    status = serializers.ChoiceField(choices=Booking.Status.choices, source="booking.status")
    starts_on = serializers.DateField(source="booking.starts_on")
    ends_on = serializers.DateField(source="booking.ends_on")
    guests = serializers.IntegerField(source="booking.guaranteed")
    spaces = serializers.SerializerMethodField()
    number = serializers.IntegerField(allow_null=True)
    has_draft = serializers.BooleanField()
    stale = serializers.BooleanField()
    waiting = serializers.ListField(child=serializers.ChoiceField(choices=Team.choices))
    to_read = serializers.ListField(
        child=serializers.ChoiceField(choices=Team.choices),
        help_text="Équipes de la personne qui n'ont pas encore confirmé",
    )

    def get_spaces(self, row) -> list[str]:
        return sorted({slot.space.name for slot in row["booking"].slots.all()})


# Jour J.


class TodaySlotSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="slot.pk")
    space = serializers.CharField(source="slot.space.name")
    starts_at = LocalMoment(source="slot.starts_at")
    ends_at = LocalMoment(source="slot.ends_at")
    version = serializers.IntegerField(source="slot.version")
    over = serializers.BooleanField(help_text="L'heure de fin est passée")
    next_at = LocalMoment(allow_null=True, help_text="Montage suivant dans cette salle")
    threatened = serializers.BooleanField(help_text="Le démontage mordrait sur ce montage")


class TodayStepSerializer(serializers.Serializer):
    key = serializers.UUIDField(source="item.key")
    team = serializers.CharField(source="item.team", allow_blank=True)
    starts_at = LocalMoment(source="item.starts_at")
    label = serializers.CharField(source="item.label")
    late = serializers.BooleanField()
    done = StepDoneSerializer(allow_null=True)


class TodayExtraSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="pk")
    label = serializers.CharField()
    quantity = serializers.SerializerMethodField()

    def get_quantity(self, row) -> str:
        return f"{row.quantity.normalize():f}"


class TodayTabSerializer(serializers.Serializer):
    """Compte au point de vente, sans montant."""

    level = serializers.ChoiceField(
        choices=tabs.LEVELS, allow_null=True, help_text="Vide : aucun compte"
    )
    open_orders = serializers.IntegerField()


class TodayEventSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="booking.pk")
    version = serializers.IntegerField(source="booking.version")
    number = serializers.CharField(source="booking.number")
    title = serializers.CharField(source="booking.title")
    customer = serializers.CharField(source="booking.customer.display_name")
    contact_name = serializers.CharField(source="booking.contact_name", allow_blank=True)
    contact_phone = serializers.CharField(source="booking.contact_phone", allow_blank=True)
    status = serializers.ChoiceField(choices=Booking.Status.choices, source="booking.status")
    starts_on = serializers.DateField(source="booking.starts_on")
    guaranteed = serializers.IntegerField(source="booking.guaranteed")
    present = serializers.IntegerField(source="booking.present", allow_null=True)
    needs_return = serializers.BooleanField(help_text="Matériel sorti, pas encore noté rendu")
    tab = TodayTabSerializer()
    returned = serializers.SerializerMethodField()
    return_note = serializers.CharField(source="booking.return_note", allow_blank=True)
    slots = TodaySlotSerializer(many=True)
    sheet_number = serializers.IntegerField(allow_null=True)
    stale = serializers.BooleanField()
    waiting = serializers.ListField(child=serializers.ChoiceField(choices=Team.choices))
    steps = TodayStepSerializer(many=True)
    extras = TodayExtraSerializer(many=True, source="booking.supplements")

    def get_returned(self, row) -> bool:
        return row["booking"].returned_at is not None


class TodayServiceSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="pk")
    label = serializers.CharField()


class EventTodaySerializer(serializers.Serializer):
    day = serializers.DateField()
    today = serializers.DateField()
    now = LocalMoment()
    events = TodayEventSerializer(many=True)
    services = TodayServiceSerializer(many=True, help_text="Prestations à compter, sans leur prix")


class TodayFilter(serializers.Serializer):
    day = serializers.DateField(required=False)


class EventExtendInput(EventVersionInput):
    slot_id = serializers.UUIDField()
    ends_at = LocalMoment()


class EventConsumeInput(serializers.Serializer):
    service_id = serializers.UUIDField()
    quantity = quantity_field()

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantité positive attendue.")
        return value


class SheetBase(EventsView):
    def may(self, code) -> bool:
        return self.rights.has(code, self.establishment_id)

    @property
    def sees_all(self) -> bool:
        return self.may(EDIT) or self.may(EXECUTE)

    def readable(self, pk) -> Booking:
        """Fiche que la personne peut lire ; une équipe étrangère à l'événement reçoit 404."""
        booking = (
            Booking.objects.select_related("customer", "owner")
            .filter(establishment_id=self.establishment_id)
            .get(pk=pk)
        )
        if self.sees_all:
            return booking
        mine = sheets.teams_of(self.establishment_id, self.request.user.pk)
        read = sheets.reading(booking)
        if not any(read[team]["number"] is not None for team in mine):
            raise Booking.DoesNotExist
        return booking

    def shown(self, pk, status=200):
        booking, user_id = self.readable(pk), self.request.user.pk
        found = sheets.view(booking, user_id=user_id, sees_all=self.sees_all)
        may_edit = self.may(EDIT)
        data = {
            **found,
            "booking": booking,
            "draft": sheets.draft_view(booking) if may_edit else None,
            "can_prepare": may_edit and sheets.can_prepare(booking),
            "allergy_days": sheets.allergy_days(self.establishment_id),
            "billing": self.billing(booking),
        }
        context = {"zone": self.zone(), "mine": found["mine"], "user_id": user_id}
        return Response(EventSheetSerializer(data, context=context).data, status=status)

    def billing(self, booking):
        found = account.view(booking) if self.may(BILL) else None
        if found is None:
            return None
        currency = found["quote"].currency
        return {
            "currency": currency,
            **{name: money_in(found[name], currency) for name in ("total", "paid", "left")},
        }


@headers
class TeamsView(SheetBase):
    required = {"GET": EDIT, "PUT": EDIT}

    def answer(self):
        place = self.establishment_id
        data = {
            "teams": [{"team": t, "members": m} for t, m in sheets.members(place).items()],
            "people": sheets.readers(place),
        }
        return Response(EventTeamsSerializer(data).data)

    @extend_schema(responses=EventTeamsSerializer)
    def get(self, request):
        return self.answer()

    @extend_schema(request=EventTeamInput, responses=EventTeamsSerializer)
    def put(self, request):
        sheets.set_team(self.establishment_id, **valid(EventTeamInput, request))
        return self.answer()


@headers
class SheetListView(SheetBase):
    required = {"GET": VIEW}

    @extend_schema(operation_id="event_sheets_list", responses=SheetRowSerializer(many=True))
    def get(self, request):
        rows = sheets.listing(
            self.establishment_id, user_id=request.user.pk, sees_all=self.sees_all
        )
        return Response(SheetRowSerializer(rows, many=True).data)


@headers
class SheetView(SheetBase):
    """Lire ; ouvrir, enregistrer ou jeter le brouillon."""

    required = {"GET": VIEW, "POST": EDIT, "PUT": EDIT, "DELETE": EDIT}

    @extend_schema(responses=EventSheetSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=None, responses={201: EventSheetSerializer})
    def post(self, request, pk):
        self.here(Booking, pk)
        sheets.create(pk, user_id=request.user.pk)
        return self.shown(pk, 201)

    @extend_schema(request=SheetSaveInput, responses=EventSheetSerializer)
    def put(self, request, pk):
        self.here(Booking, pk)
        values = valid(SheetSaveInput, request)
        sheets.save(pk, expected_version=values["version"], items=values["items"])
        return self.shown(pk)

    @extend_schema(parameters=[SheetVersionFilter], responses=EventSheetSerializer)
    def delete(self, request, pk):
        self.here(Booking, pk)
        sheets.discard(pk, expected_version=asked(SheetVersionFilter, request)["version"])
        return self.shown(pk)


@headers
class SheetPublishView(SheetBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventVersionInput, responses=EventSheetSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventVersionInput, request)
        sheets.publish(pk, expected_version=values["version"], user_id=request.user.pk)
        return self.shown(pk)


@headers
class SheetAcknowledgeView(SheetBase):
    required = {"POST": VIEW}

    @extend_schema(request=SheetAcknowledgeInput, responses=EventSheetSerializer)
    def post(self, request, pk):
        self.readable(pk)
        sheets.acknowledge(pk, user_id=request.user.pk, **valid(SheetAcknowledgeInput, request))
        return self.shown(pk)


@headers
class SheetStepView(SheetBase):
    required = {"POST": VIEW}

    @extend_schema(request=SheetStepInput, responses={204: None})
    def post(self, request, pk):
        self.readable(pk)
        sheets.mark(
            pk, user_id=request.user.pk, sees_all=self.sees_all, **valid(SheetStepInput, request)
        )
        return Response(status=204)


@headers
class SheetPdfView(SheetBase):
    """La partie d'une équipe, à imprimer."""

    required = {"GET": VIEW}

    @extend_schema(
        parameters=[SheetPdfFilter],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request, pk):
        booking, team = self.readable(pk), asked(SheetPdfFilter, request)["team"]
        found = sheets.view(booking, user_id=request.user.pk, sees_all=self.sees_all)
        part = next((p for p in found["parts"] if p["team"] == team), None)
        if part is None:
            raise Sheet.DoesNotExist
        content = sheet_documents.render(booking, found["sheet"], part)
        response = HttpResponse(content, content_type="application/pdf")
        name = f"fiche-{booking.number}-v{found['sheet'].number}-{team}.pdf"
        response["Content-Disposition"] = f'inline; filename="{name}"'
        return response


@headers
class SheetPlanView(SheetBase):
    """Plan d'une salle de l'événement, sans droit sur les espaces. 204 : pas de plan."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk, space_id):
        booking = self.readable(pk)
        return sent(Space.objects.filter(slots__booking=booking).distinct().get(pk=space_id).plan)


@headers
class TodayView(SheetBase):
    required = {"GET": EXECUTE}

    @extend_schema(parameters=[TodayFilter], responses=EventTodaySerializer)
    def get(self, request):
        place = self.establishment_id
        today = quotes.today(place)
        day = asked(TodayFilter, request).get("day", today)
        data = {
            "day": day,
            "today": today,
            "now": common.now(),
            "events": running.board(place, day),
            "services": running.services(place).order_by("label"),
        }
        return Response(EventTodaySerializer(data, context={"zone": self.zone()}).data)


@headers
class StartView(SheetBase):
    required = {"POST": EXECUTE}

    @extend_schema(request=EventVersionInput, responses={204: None})
    def post(self, request, pk):
        self.here(Booking, pk)
        running.start(pk, expected_version=valid(EventVersionInput, request)["version"])
        return Response(status=204)


@headers
class ExtendView(SheetBase):
    """La salle se garde plus longtemps ; `version` est celle du créneau."""

    required = {"POST": EXECUTE}

    @extend_schema(request=EventExtendInput, responses={204: None})
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventExtendInput, request)
        running.extend(
            pk,
            values["slot_id"],
            expected_version=values["version"],
            ends_at=values["ends_at"],
        )
        return Response(status=204)


@headers
class ConsumeView(SheetBase):
    required = {"POST": EXECUTE}

    @extend_schema(request=EventConsumeInput, responses={204: None})
    def post(self, request, pk):
        self.here(Booking, pk)
        running.consume(pk, user_id=request.user.pk, **valid(EventConsumeInput, request))
        return Response(status=204)


@headers
class EndView(SheetBase):
    """Fin et personnes venues, sans ouvrir le compte ; rappelée, elle les corrige."""

    required = {"POST": EXECUTE}

    @extend_schema(request=EventPresentInput, responses={204: None})
    def post(self, request, pk):
        end_of(self.here(Booking, pk), valid(EventPresentInput, request))
        return Response(status=204)
