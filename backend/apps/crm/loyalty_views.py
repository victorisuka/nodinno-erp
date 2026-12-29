"""Fidélité : /api/v1/crm/loyalty/… (spécifications du CRM, 8 et 13.2 ; lot CRM-L8)."""

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.pms.services import history as hotel
from apps.socle.services import customers as customer_files
from apps.socle.services import history as pieces
from apps.socle.services import languages

from .models import LoyaltyAccount, LoyaltyMovement, LoyaltyStep
from .services import loyalty, tastes
from .services import loyalty_program as programs
from .views import CrmView, asked, headers, valid

LANGUAGES = languages.CHOICES


def point_field(**more):
    return serializers.DecimalField(max_digits=10, decimal_places=4, min_value=0, **more)


# Programme.


class LoyaltyWordsSerializer(serializers.Serializer):
    fr = serializers.CharField(max_length=60, allow_blank=True)
    en = serializers.CharField(max_length=60, allow_blank=True, required=False, default="")


class LoyaltyBenefitsSerializer(serializers.Serializer):
    fr = serializers.ListField(child=serializers.CharField(max_length=120, allow_blank=True))
    en = serializers.ListField(
        child=serializers.CharField(max_length=120, allow_blank=True), required=False, default=list
    )


class LoyaltyTermsSerializer(serializers.Serializer):
    fr = serializers.CharField(max_length=20_000, allow_blank=True)
    en = serializers.CharField(max_length=20_000, allow_blank=True, required=False, default="")


class LoyaltyLevelSerializer(serializers.Serializer):
    key = serializers.CharField(max_length=36, required=False, allow_blank=True, default="")
    name = LoyaltyWordsSerializer()
    nights = serializers.IntegerField(allow_null=True, min_value=0, max_value=366)
    points = serializers.IntegerField(allow_null=True, min_value=0, max_value=10_000_000)
    multiplier = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0)
    benefits = LoyaltyBenefitsSerializer()
    upgrade = serializers.BooleanField(
        required=False, default=False, help_text="Surclassement quand une chambre reste libre."
    )


class LoyaltyRulesSerializer(serializers.Serializer):
    base_rate = point_field(help_text="Points par unité de la devise principale, hors taxe.")
    point_value = point_field(help_text="Valeur d'un point dans cette devise.")
    families = serializers.ListField(child=serializers.CharField(max_length=40))
    excluded_sources = serializers.ListField(child=serializers.CharField(max_length=20))
    exclude_events = serializers.BooleanField()
    expiry_months = serializers.IntegerField(min_value=0, max_value=120)
    approval_over = serializers.IntegerField(min_value=0, max_value=loyalty.MAX_POINTS)
    levels = LoyaltyLevelSerializer(many=True, max_length=programs.MAX_LEVELS)
    terms = LoyaltyTermsSerializer()


class LoyaltyReturnSerializer(serializers.Serializer):
    key = serializers.CharField()
    percent = serializers.DecimalField(max_digits=12, decimal_places=2)


class LoyaltyVersionSerializer(LoyaltyRulesSerializer):
    number = serializers.IntegerField(help_text="Zéro : le brouillon.")
    currency = serializers.CharField()
    valid_from = serializers.DateField(allow_null=True)
    reduced = serializers.BooleanField()
    version = serializers.IntegerField(source="revision")
    returns = serializers.SerializerMethodField(help_text="Ce que chaque niveau rend, en %.")

    @extend_schema_field(LoyaltyReturnSerializer(many=True))
    def get_returns(self, row) -> list[dict]:
        return LoyaltyReturnSerializer(programs.returns(row), many=True).data


class LoyaltyHouseSerializer(serializers.Serializer):
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    joined_on = serializers.DateField()
    left_on = serializers.DateField(allow_null=True)


class LoyaltyChoiceSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class LoyaltyProgramSerializer(serializers.Serializer):
    name = serializers.CharField()
    state = serializers.ChoiceField(choices=programs.STATES)
    ends_on = serializers.DateField(allow_null=True)
    currency = serializers.CharField()
    current = LoyaltyVersionSerializer(allow_null=True)
    upcoming = LoyaltyVersionSerializer(many=True)
    draft = LoyaltyVersionSerializer(allow_null=True)
    houses = LoyaltyHouseSerializer(many=True)
    here = serializers.BooleanField(help_text="L'établissement actif participe, ou participera.")
    members = serializers.IntegerField()
    families = LoyaltyChoiceSerializer(many=True)
    sources = serializers.ListField(child=serializers.CharField())


class LoyaltyDraftInput(LoyaltyRulesSerializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=80, allow_blank=True)


class LoyaltyDraftVersion(serializers.Serializer):
    version = serializers.IntegerField()


class LoyaltyPublishInput(LoyaltyDraftVersion):
    valid_from = serializers.DateField()


class LoyaltyEndInput(serializers.Serializer):
    ends_on = serializers.DateField(allow_null=True, help_text="Vide : le programme continue.")


class LoyaltyHouseInput(serializers.Serializer):
    joins = serializers.BooleanField()
    day = serializers.DateField()


class LoyaltyCostLevelSerializer(LoyaltyReturnSerializer):
    cost = serializers.DecimalField(max_digits=20, decimal_places=2)


class LoyaltySimulationSerializer(serializers.Serializer):
    establishments = serializers.IntegerField()
    sales = serializers.DecimalField(max_digits=20, decimal_places=2)
    currency = serializers.CharField()
    levels = LoyaltyCostLevelSerializer(many=True)


class ProgramView(CrmView):
    required = {"POST": programs.MANAGE}

    @property
    def today(self):
        return tastes.today(self.establishment_id)

    def shown(self, status=200):
        today, program, kept = self.today, programs.one(), programs.last()
        houses = programs.houses()
        found = {
            "name": program.name if program else "",
            "state": programs.state(program, today),
            "ends_on": program and program.ends_on,
            "currency": pieces.base_currency(),
            "current": programs.in_force(today),
            "upcoming": programs.published().filter(valid_from__gt=today).order_by("number")
            if kept
            else [],
            "draft": programs.draft(),
            "houses": houses,
            "here": any(
                row.establishment_id == self.establishment_id and row.left_on is None
                for row in houses
            ),
            "members": LoyaltyAccount.objects.exclude(status="clos").count(),
            "families": [{"code": code, "name": name} for code, name in pieces.families().items()],
            "sources": hotel.SOURCES,
        }
        return Response(LoyaltyProgramSerializer(found).data, status)


@headers
class LoyaltyProgramView(ProgramView):
    required = {"GET": programs.MANAGE, "POST": programs.MANAGE}

    @extend_schema(responses=LoyaltyProgramSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=None, responses={201: LoyaltyProgramSerializer})
    def post(self, request):
        """Ouvre un brouillon : la version en cours, ou les exemples des spécifications."""
        programs.prepare(self.rights)
        return self.shown(201)


@headers
class LoyaltyDraftView(ProgramView):
    required = {"PUT": programs.MANAGE, "DELETE": programs.MANAGE}

    @extend_schema(request=LoyaltyDraftInput, responses=LoyaltyProgramSerializer)
    def put(self, request):
        data = valid(LoyaltyDraftInput, request)
        programs.save(self.rights, version=data.pop("version"), name=data.pop("name"), data=data)
        return self.shown()

    @extend_schema(request=LoyaltyDraftVersion, responses=LoyaltyProgramSerializer)
    def delete(self, request):
        programs.discard(self.rights, **valid(LoyaltyDraftVersion, request))
        return self.shown()


@headers
class LoyaltyPublishView(ProgramView):
    @extend_schema(request=LoyaltyPublishInput, responses=LoyaltyProgramSerializer)
    def post(self, request):
        programs.publish(self.rights, today=self.today, **valid(LoyaltyPublishInput, request))
        return self.shown()


@headers
class LoyaltyEndView(ProgramView):
    @extend_schema(request=LoyaltyEndInput, responses=LoyaltyProgramSerializer)
    def post(self, request):
        programs.end(self.rights, today=self.today, **valid(LoyaltyEndInput, request))
        return self.shown()


@headers
class LoyaltyHouseView(ProgramView):
    """L'établissement actif rejoint ou quitte le programme."""

    @extend_schema(request=LoyaltyHouseInput, responses=LoyaltyProgramSerializer)
    def post(self, request):
        data = valid(LoyaltyHouseInput, request)
        act = programs.join if data["joins"] else programs.leave
        act(self.rights, self.establishment_id, day=data["day"])
        return self.shown()


@headers
class LoyaltySimulationView(ProgramView):
    required = {"GET": programs.MANAGE}

    @extend_schema(responses=LoyaltySimulationSerializer)
    def get(self, request):
        """Le brouillon sur douze mois de ventes, comme si chaque client connu était membre."""
        row = programs.draft() or programs.last()
        return Response(LoyaltySimulationSerializer(programs.simulate(row, self.today)).data)


# Comptes.


class LoyaltyAccountRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    customer_id = serializers.UUIDField(allow_null=True)
    customer = serializers.CharField()
    status = serializers.ChoiceField(choices=LoyaltyAccount.Status.choices)
    level = serializers.CharField()
    balance = serializers.IntegerField()
    joined_on = serializers.DateField()


class LoyaltyNextSerializer(serializers.Serializer):
    name = serializers.CharField()
    nights = serializers.IntegerField(allow_null=True)
    points = serializers.IntegerField(allow_null=True)


class LoyaltyStepSerializer(serializers.Serializer):
    level = serializers.CharField()
    since = serializers.DateField()
    reason = serializers.ChoiceField(choices=LoyaltyStep.Reason.choices)


class LoyaltyWaitingSerializer(serializers.Serializer):
    points = serializers.IntegerField()
    reason = serializers.CharField()


class LoyaltyAccountSerializer(LoyaltyAccountRowSerializer):
    reserved = serializers.IntegerField(help_text="Points réservés sur une note en cours.")
    version = serializers.IntegerField()
    establishment = serializers.CharField(source="establishment.name")
    method = serializers.ChoiceField(choices=loyalty.METHODS)
    terms_number = serializers.IntegerField(source="terms.number")
    level_since = serializers.DateField()
    benefits = serializers.ListField(child=serializers.CharField())
    nights_year = serializers.IntegerField()
    points_year = serializers.IntegerField()
    next = LoyaltyNextSerializer(allow_null=True)
    ends_on = serializers.DateField(
        allow_null=True, help_text="Fin annoncée du niveau, faute de l'avoir gardé."
    )
    expires_on = serializers.DateField(allow_null=True)
    mine = serializers.BooleanField(help_text="Le compte de la personne connectée.")
    staff_id = serializers.UUIDField(allow_null=True)
    staff = serializers.CharField()
    waiting = LoyaltyWaitingSerializer(allow_null=True)
    steps = LoyaltyStepSerializer(many=True)


class LoyaltyMovementSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=LoyaltyMovement.Kind.choices)
    points = serializers.IntegerField()
    occurred_on = serializers.DateField()
    establishment = serializers.SerializerMethodField()
    reference = serializers.CharField()
    reason = serializers.CharField()

    def get_establishment(self, row) -> str:
        return row.establishment.name if row.establishment_id else ""


class LoyaltyAccountFilter(serializers.Serializer):
    search = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class LoyaltyJoinInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    method = serializers.ChoiceField(choices=loyalty.METHODS)
    terms_number = serializers.IntegerField(help_text="Version du règlement présentée.")


class LoyaltyAdjustInput(LoyaltyDraftVersion):
    points = serializers.IntegerField(min_value=-loyalty.MAX_POINTS, max_value=loyalty.MAX_POINTS)
    reason = serializers.CharField(max_length=300)


class LoyaltyStatusInput(LoyaltyDraftVersion):
    status = serializers.ChoiceField(choices=LoyaltyAccount.Status.choices)
    reason = serializers.CharField(max_length=300)


class LoyaltyStaffInput(LoyaltyDraftVersion):
    user_id = serializers.UUIDField(allow_null=True, help_text="Vide : retirer le lien.")


class LoyaltyColleagueSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="user_id")
    name = serializers.SerializerMethodField()

    def get_name(self, row) -> str:
        return f"{row.user.first_name} {row.user.last_name}".strip()


class LoyaltyCustomerSerializer(serializers.Serializer):
    """Ce qu'il faut pour proposer l'adhésion, ou montrer le compte."""

    account = LoyaltyAccountRowSerializer(allow_null=True)
    open = serializers.BooleanField(help_text="Le programme est ouvert dans cet établissement.")
    reason = serializers.CharField(help_text="Pourquoi cette fiche ne peut pas adhérer.")
    program = serializers.CharField()
    terms_number = serializers.IntegerField(allow_null=True)
    terms = LoyaltyTermsSerializer(allow_null=True)
    language = serializers.ChoiceField(choices=LANGUAGES)


class AccountView(CrmView):
    def detail(self, row, status=200):
        found = loyalty.detail(row, tastes.today(self.establishment_id), self.request.user.pk)
        return Response(LoyaltyAccountSerializer(found).data, status)


@headers
class LoyaltyAccountListView(AccountView):
    required = {"GET": loyalty.VIEW, "POST": loyalty.CREATE}

    @extend_schema(
        parameters=[LoyaltyAccountFilter], responses=LoyaltyAccountRowSerializer(many=True)
    )
    def get(self, request):
        rows = loyalty.search(asked(LoyaltyAccountFilter, request)["search"])
        rules = programs.last()
        return self.paged(
            request,
            rows,
            lambda page: (
                LoyaltyAccountRowSerializer(
                    [loyalty.card(row, rules) for row in page], many=True
                ).data
            ),
        )

    @extend_schema(request=LoyaltyJoinInput, responses={201: LoyaltyAccountSerializer})
    def post(self, request):
        row = loyalty.enrol(
            establishment_id=self.establishment_id, **valid(LoyaltyJoinInput, request)
        )
        return self.detail(row, 201)


@headers
class LoyaltyAccountView(AccountView):
    required = {"GET": loyalty.VIEW}

    @extend_schema(responses=LoyaltyAccountSerializer)
    def get(self, request, pk):
        return self.detail(LoyaltyAccount.objects.get(pk=pk))


@headers
class LoyaltyMovementView(AccountView):
    required = {"GET": loyalty.VIEW}

    @extend_schema(responses=LoyaltyMovementSerializer(many=True))
    def get(self, request, pk):
        rows = loyalty.movements(LoyaltyAccount.objects.get(pk=pk)).select_related("establishment")
        return self.paged(
            request,
            rows.order_by("-occurred_on", "-created_at"),
            lambda page: LoyaltyMovementSerializer(page, many=True).data,
        )


@headers
class LoyaltyAdjustView(AccountView):
    required = {"POST": loyalty.ADJUST}

    @extend_schema(request=LoyaltyAdjustInput, responses=LoyaltyAccountSerializer)
    def post(self, request, pk):
        data = valid(LoyaltyAdjustInput, request)
        return self.detail(loyalty.adjust(pk, establishment_id=self.establishment_id, **data))


@headers
class LoyaltyStatusView(AccountView):
    required = {"POST": loyalty.ADJUST}

    @extend_schema(request=LoyaltyStatusInput, responses=LoyaltyAccountSerializer)
    def post(self, request, pk):
        return self.detail(loyalty.set_status(pk, **valid(LoyaltyStatusInput, request)))


@headers
class LoyaltyStaffView(AccountView):
    """Déclarer que ce membre travaille ici (RG-FID-07)."""

    required = {"POST": loyalty.ADJUST}

    @extend_schema(request=LoyaltyStaffInput, responses=LoyaltyAccountSerializer)
    def post(self, request, pk):
        data = valid(LoyaltyStaffInput, request)
        if data["user_id"] and not loyalty.colleagues().filter(user=data["user_id"]).exists():
            raise NotFound
        return self.detail(loyalty.set_staff(pk, **data))


@headers
class LoyaltyColleagueView(CrmView):
    required = {"GET": loyalty.ADJUST}

    @extend_schema(responses=LoyaltyColleagueSerializer(many=True))
    def get(self, request):
        return Response(LoyaltyColleagueSerializer(loyalty.colleagues(), many=True).data)


@headers
class LoyaltyCustomerView(CrmView):
    required = {"GET": loyalty.VIEW}

    @extend_schema(responses=LoyaltyCustomerSerializer)
    def get(self, request, pk):
        customer, today = customer_files.resolve(pk), tastes.today(self.establishment_id)
        program, rules, row = programs.one(), programs.running(today), loyalty.of(customer)
        found = {
            "account": row and loyalty.card(row, programs.last()),
            "open": bool(rules) and programs.takes_part(self.establishment_id, today),
            "reason": loyalty.eligible(customer),
            "program": program.name if program else "",
            "terms_number": rules and rules.number,
            "terms": rules and rules.terms,
            "language": languages.of(customer, self.place),
        }
        return Response(LoyaltyCustomerSerializer(found).data)
