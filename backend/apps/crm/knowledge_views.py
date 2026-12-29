"""Préférences, remarques, anniversaire et demandes du client (spécifications du CRM, 4 et 11.4)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.socle.models import Customer
from apps.socle.services import customers as customer_files

from .models import CustomerNote, CustomerPreference, CustomerProfile, DataRequest, PreferenceType
from .services import birthdays, dossier, notes, profiles, requests, tastes
from .views import CONFIG, CrmView, asked, headers, valid

EDIT = "customer_preference.edit"


def person(user) -> str:
    return f"{user.first_name} {user.last_name}".strip() if user else ""


# Catalogue.


class PreferenceTypeSerializer(serializers.Serializer):
    code = serializers.CharField()
    family = serializers.ChoiceField(choices=PreferenceType.Family.choices)
    label = serializers.CharField()
    label_en = serializers.CharField()
    status = serializers.ChoiceField(choices=PreferenceType.Status.choices)
    client_only = serializers.BooleanField()
    provided = serializers.BooleanField(help_text="Fournie avec le logiciel.")


class PreferenceTypeInput(serializers.Serializer):
    family = serializers.ChoiceField(choices=PreferenceType.Family.choices)
    label = serializers.CharField(max_length=80)
    label_en = serializers.CharField(max_length=80, required=False, default="", allow_blank=True)
    client_only = serializers.BooleanField(required=False, default=False)


@headers
class PreferenceTypeListView(CrmView):
    required = {"GET": EDIT, "POST": EDIT}

    @extend_schema(responses=PreferenceTypeSerializer(many=True))
    def get(self, request):
        return Response(PreferenceTypeSerializer(tastes.catalogue().values(), many=True).data)

    @extend_schema(request=PreferenceTypeInput, responses={201: PreferenceTypeSerializer})
    def post(self, request):
        row = tastes.propose(**valid(PreferenceTypeInput, request), user_id=request.user.pk)
        return Response(PreferenceTypeSerializer(tastes.catalogue()[row.code]).data, status=201)


class PreferenceReviewInput(serializers.Serializer):
    approved = serializers.BooleanField()


@headers
class PreferenceTypeReviewView(CrmView):
    required = {"POST": CONFIG}

    @extend_schema(request=PreferenceReviewInput, responses={204: None})
    def post(self, request, code):
        tastes.review(code, **valid(PreferenceReviewInput, request), user_id=request.user.pk)
        return Response(status=204)


# Préférences et anniversaire d'un client.


class CustomerPreferenceSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="row.pk")
    code = serializers.CharField(source="row.code")
    label = serializers.CharField(source="taste.label")
    family = serializers.ChoiceField(source="taste.family", choices=PreferenceType.Family.choices)
    source = serializers.ChoiceField(source="row.source", choices=CustomerPreference.Source.choices)
    state = serializers.ChoiceField(choices=tastes.STATES)
    observations = serializers.IntegerField(source="row.observations")
    observed_on = serializers.DateField(source="row.observed_on", allow_null=True)
    confirmed_at = serializers.DateTimeField(source="row.confirmed_at", allow_null=True)


class BirthdayInput(serializers.Serializer):
    day = serializers.IntegerField(min_value=1, max_value=31)
    month = serializers.IntegerField(min_value=1, max_value=12)


class CustomerTastesSerializer(serializers.Serializer):
    preferences = CustomerPreferenceSerializer(many=True)
    birthday_known = serializers.BooleanField()
    birthday = BirthdayInput(allow_null=True, help_text="Avec le droit de lire la fiche.")


class PreferenceInput(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    source = serializers.ChoiceField(
        choices=[CustomerPreference.Source.CLIENT, CustomerPreference.Source.TEAM]
    )


@headers
class CustomerPreferenceView(CrmView):
    required = {"GET": profiles.SUMMARY, "POST": EDIT}

    @extend_schema(responses=CustomerTastesSerializer)
    def get(self, request, pk):
        customer = customer_files.resolve(pk)
        profile = CustomerProfile.objects.filter(customer=customer).first()
        known = bool(profile and profile.birthday_day)
        # Relation client et marketing seuls (4.1) ; l'accueil le voit pendant le séjour.
        shown = known and self.rights.has(profiles.VIEW, self.establishment_id)
        return Response(
            CustomerTastesSerializer(
                {
                    "preferences": tastes.of(customer),
                    "birthday_known": known,
                    "birthday": {"day": profile.birthday_day, "month": profile.birthday_month}
                    if shown
                    else None,
                }
            ).data
        )

    @extend_schema(request=PreferenceInput, responses={204: None})
    def post(self, request, pk):
        tastes.record(
            pk,
            **valid(PreferenceInput, request),
            establishment_id=self.establishment_id,
            user_id=request.user.pk,
        )
        return Response(status=204)


@headers
class PreferenceView(CrmView):
    required = {"DELETE": EDIT}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        tastes.remove(pk)
        return Response(status=204)


@headers
class PreferenceConfirmView(CrmView):
    required = {"POST": EDIT}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        tastes.confirm(pk, user_id=request.user.pk)
        return Response(status=204)


@headers
class BirthdayView(CrmView):
    required = {"PUT": EDIT, "DELETE": EDIT}

    @extend_schema(request=BirthdayInput, responses={204: None})
    def put(self, request, pk):
        birthdays.record(pk, **valid(BirthdayInput, request))
        return Response(status=204)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        birthdays.forget(pk)
        return Response(status=204)


# Remarques.


class CustomerNoteSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    body = serializers.SerializerMethodField()
    visibility = serializers.ChoiceField(choices=CustomerNote.Visibility.choices)
    establishment = serializers.CharField(source="establishment.name")
    author = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    here = serializers.SerializerMethodField(help_text="Écrite dans cet établissement.")
    correctable = serializers.SerializerMethodField()
    replaced = serializers.SerializerMethodField()
    hidden_at = serializers.DateTimeField(allow_null=True)
    hidden_by = serializers.SerializerMethodField()
    hidden_reason = serializers.SerializerMethodField()

    def get_body(self, row) -> str:
        # Un accès du support ne lit pas les remarques (15.3).
        return "" if self.context["support"] else row.body

    def get_author(self, row) -> str:
        return person(row.author)

    def get_here(self, row) -> bool:
        return row.establishment_id == self.context["establishment_id"]

    def get_correctable(self, row) -> bool:
        return notes.correctable(row, self.context["user_id"])

    def get_replaced(self, row) -> bool:
        return getattr(row, "replacement", None) is not None

    def get_hidden_by(self, row) -> str:
        return person(row.hidden_by)

    def get_hidden_reason(self, row) -> str:
        return "" if self.context["support"] else row.hidden_reason


class CustomerNoteInput(serializers.Serializer):
    body = serializers.CharField(max_length=280)
    visibility = serializers.ChoiceField(
        choices=CustomerNote.Visibility.choices,
        required=False,
        default=CustomerNote.Visibility.ESTABLISHMENT,
    )


class NoteHideInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)


@headers
class CustomerNoteListView(CrmView):
    required = {"GET": profiles.SUMMARY, "POST": notes.CREATE}

    @extend_schema(responses=CustomerNoteSerializer(many=True))
    def get(self, request, pk):
        rows = notes.listing(
            customer_files.resolve(pk),
            self.rights,
            request.user.pk,
            profiles.places(self.rights, profiles.SUMMARY),
        )
        context = {
            "support": self.support is not None,
            "establishment_id": self.establishment_id,
            "user_id": request.user.pk,
        }
        return Response(CustomerNoteSerializer(rows, many=True, context=context).data)

    @extend_schema(request=CustomerNoteInput, responses={204: None})
    def post(self, request, pk):
        notes.create(
            pk,
            establishment_id=self.establishment_id,
            user_id=request.user.pk,
            **valid(CustomerNoteInput, request),
        )
        return Response(status=204)


class _NoteView(CrmView):
    def own(self, pk):
        """Une remarque se traite depuis son établissement ; illisible, elle n'existe pas."""
        found = notes.readable(self.rights, self.request.user.pk, [self.establishment_id])
        if not found.filter(pk=pk).exists():
            raise NotFound
        return pk


@headers
class NoteView(_NoteView):
    """Correction par son auteur, pendant 24 heures."""

    required = {"PUT": notes.CREATE}

    @extend_schema(request=CustomerNoteInput, responses={204: None})
    def put(self, request, pk):
        notes.correct(self.own(pk), user_id=request.user.pk, **valid(CustomerNoteInput, request))
        return Response(status=204)


@headers
class NoteReplaceView(_NoteView):
    required = {"POST": notes.CREATE}

    @extend_schema(request=CustomerNoteInput, responses={204: None})
    def post(self, request, pk):
        notes.replace(self.own(pk), user_id=request.user.pk, **valid(CustomerNoteInput, request))
        return Response(status=204)


@headers
class NoteHideView(_NoteView):
    required = {"POST": notes.HIDE}

    @extend_schema(request=NoteHideInput, responses={204: None})
    def post(self, request, pk):
        notes.hide(self.own(pk), user_id=request.user.pk, **valid(NoteHideInput, request))
        return Response(status=204)


# Demandes du client sur ses données.


class DataRequestSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    customer_id = serializers.UUIDField()
    customer_number = serializers.CharField(source="customer.number")
    customer_name = serializers.CharField(source="customer.display_name")
    erased = serializers.SerializerMethodField()
    kind = serializers.ChoiceField(choices=DataRequest.Kind.choices)
    status = serializers.ChoiceField(choices=DataRequest.Status.choices)
    received_on = serializers.DateField()
    due_on = serializers.DateField()
    days_left = serializers.SerializerMethodField(help_text="Négatif : en retard.")
    identity_checked_by = serializers.SerializerMethodField()
    file_given_at = serializers.DateTimeField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    refusal_reason = serializers.CharField()

    def get_erased(self, row) -> bool:
        return row.customer.status == Customer.Status.ANONYMISED

    def get_days_left(self, row) -> int:
        return (row.due_on - self.context["today"]).days

    def get_identity_checked_by(self, row) -> str:
        return person(row.identity_checked_by)


class DataRequestInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=DataRequest.Kind.choices)
    received_on = serializers.DateField()
    identity_checked = serializers.BooleanField()


class DataRequestFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=DataRequest.Status.choices, required=False, default="")


class DataRequestClose(serializers.Serializer):
    refusal_reason = serializers.CharField(
        max_length=300, required=False, default="", allow_blank=True
    )


class _RequestView(CrmView):
    def rows(self):
        return DataRequest.objects.filter(establishment=self.establishment_id).select_related(
            "customer", "identity_checked_by"
        )

    def shown(self, rows, **options):
        context = {"today": tastes.today(self.establishment_id)}
        return DataRequestSerializer(rows, context=context, **options).data

    def own(self, pk):
        return self.rows().get(pk=pk).pk


@headers
class DataRequestListView(_RequestView):
    required = {"GET": requests.EXPORT, "POST": requests.EXPORT}

    @extend_schema(parameters=[DataRequestFilter], responses=DataRequestSerializer(many=True))
    def get(self, request):
        rows = self.rows().order_by("due_on", "id")
        status = asked(DataRequestFilter, request)["status"]
        if status:
            rows = rows.filter(status=status)
        return self.paged(request, rows, lambda page: self.shown(page, many=True))

    @extend_schema(request=DataRequestInput, responses={201: DataRequestSerializer})
    def post(self, request):
        row = requests.create(
            establishment_id=self.establishment_id,
            user_id=request.user.pk,
            **valid(DataRequestInput, request),
        )
        return Response(self.shown(row), status=201)


@headers
class DataRequestFileView(_RequestView):
    """Fichier du client, produit à chaque appel et journalisé ; jamais gardé."""

    required = {"POST": requests.EXPORT}

    @extend_schema(request=None, responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def post(self, request, pk):
        if self.support is not None:
            self.deny(None, requests.EXPORT)
        name, content = dossier.produce(self.own(pk))
        response = HttpResponse(content, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["Cache-Control"] = "no-store"
        return response


@headers
class DataRequestCloseView(_RequestView):
    required = {"POST": requests.EXPORT}

    @extend_schema(request=DataRequestClose, responses=DataRequestSerializer)
    def post(self, request, pk):
        row = requests.close(
            self.own(pk), user_id=request.user.pk, **valid(DataRequestClose, request)
        )
        return Response(self.shown(row))
