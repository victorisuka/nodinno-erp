"""Linge des clients : tarif et tickets, /api/v1/laundry/articles… et tickets… (E194, E195)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import files, uploads
from apps.socle.services import money

from .models import Article, Claim, ListStatus, Service, Ticket, TicketPhoto
from .services import articles, claims, slips, tickets
from .views import (
    CONFIG,
    LaundryView,
    LinenArchivedFilter,
    LinenArchiveInput,
    LinenReasonInput,
    asked,
    headers,
    names,
    valid,
)

VIEW, CREATE = tickets.VIEW, tickets.CREATE
HAND_OVER, ADJUST = tickets.HAND_OVER, tickets.ADJUST
Status = Ticket.Status


# Tarif.


class LaundryPriceSerializer(serializers.Serializer):
    service = serializers.ChoiceField(choices=Service.choices)
    price = serializers.DecimalField(max_digits=16, decimal_places=2, min_value=0)
    delay_hours = serializers.IntegerField(min_value=1, max_value=720)


class LaundryArticleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    sales_family = serializers.CharField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    prices = LaundryPriceSerializer(many=True)
    version = serializers.IntegerField()


class LaundryArticleInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    sales_family = serializers.CharField(max_length=40)
    prices = LaundryPriceSerializer(many=True, max_length=3)


class LaundryArticleEdit(LaundryArticleInput):
    version = serializers.IntegerField()


class LaundryFamilySerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class LaundryTicketOptionsSerializer(serializers.Serializer):
    currency = serializers.CharField()
    prices_include_tax = serializers.BooleanField()
    cutoff = serializers.CharField(allow_null=True, help_text="Heure limite de dépôt, HH:MM")
    express_percent = serializers.IntegerField()
    express_hours = serializers.IntegerField(help_text="Zéro : l'heure se saisit")
    claim_cap = serializers.IntegerField(help_text="Zéro : aucun plafond fixé")
    stays = serializers.BooleanField(help_text="L'hébergement est actif ici")
    families = LaundryFamilySerializer(many=True)


class ArticleView(LaundryView):
    def shown(self, rows) -> list[dict]:
        currency = self.currency()
        return [
            {
                "id": row.pk,
                "name": row.name,
                "sales_family": row.sales_family,
                "status": row.status,
                "version": row.version,
                "prices": [
                    {
                        "service": price.service,
                        "price": money.quantize(price.price, currency),
                        "delay_hours": price.delay_hours,
                    }
                    for price in sorted(
                        row.prices.all(), key=lambda p: Service.values.index(p.service)
                    )
                ],
            }
            for row in rows
        ]

    def one(self, article, status=200):
        return Response(LaundryArticleSerializer(self.shown([article])[0]).data, status=status)


@headers
class ArticleListView(ArticleView):
    required = {"GET": VIEW, "POST": CONFIG}

    @extend_schema(parameters=[LinenArchivedFilter], responses=LaundryArticleSerializer(many=True))
    def get(self, request):
        rows = Article.objects.filter(establishment_id=self.establishment_id)
        if not asked(LinenArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        rows = self.shown(rows.prefetch_related("prices").order_by("name"))
        return Response(LaundryArticleSerializer(rows, many=True).data)

    @extend_schema(request=LaundryArticleInput, responses={201: LaundryArticleSerializer})
    def post(self, request):
        return self.one(
            articles.create(self.establishment_id, **valid(LaundryArticleInput, request)), 201
        )


@headers
class ArticleDetailView(ArticleView):
    required = {"PUT": CONFIG}

    @extend_schema(request=LaundryArticleEdit, responses=LaundryArticleSerializer)
    def put(self, request, pk):
        self.here(Article, pk)
        data = valid(LaundryArticleEdit, request)
        return self.one(articles.update(pk, expected_version=data.pop("version"), **data))


@headers
class ArticleArchiveView(ArticleView):
    required = {"POST": CONFIG}

    @extend_schema(request=LinenArchiveInput, responses=LaundryArticleSerializer)
    def post(self, request, pk):
        self.here(Article, pk)
        data = valid(LinenArchiveInput, request)
        return self.one(
            articles.set_archived(pk, expected_version=data["version"], archived=data["archived"])
        )


# Dépôt.


class LaundryStaySerializer(serializers.Serializer):
    """Le nécessaire pour reconnaître la personne : ni pièce, ni solde, ni plafond."""

    stay_id = serializers.UUIDField()
    room = serializers.CharField()
    names = serializers.CharField()
    departure = serializers.DateField()
    refusal = serializers.ChoiceField(
        choices=["IMPUTATION_BLOQUEE", "PLAFOND_ATTEINT"],
        allow_blank=True,
        help_text="Vide : le ticket peut aller sur la chambre",
    )


class LaundryCustomerSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(source="display_name")
    number = serializers.CharField()


class LaundryTicketLineInput(serializers.Serializer):
    article_id = serializers.UUIDField()
    service = serializers.ChoiceField(choices=Service.choices)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    colour = serializers.CharField(max_length=30, required=False, allow_blank=True)
    brand = serializers.CharField(max_length=40, required=False, allow_blank=True)
    condition = serializers.CharField(max_length=200, required=False, allow_blank=True)


class LaundryTicketPreviewInput(serializers.Serializer):
    stay_id = serializers.UUIDField(required=False, allow_null=True)
    customer_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Client extérieur"
    )
    express = serializers.BooleanField(required=False, default=False)
    promised_at = serializers.DateTimeField(
        required=False, allow_null=True, help_text="Vide : calculée selon le tarif"
    )
    lines = LaundryTicketLineInput(many=True, max_length=50)


class LaundryTicketDraft(LaundryTicketPreviewInput):
    instructions = serializers.CharField(max_length=300, required=False, allow_blank=True)
    announced = serializers.IntegerField(
        min_value=0,
        max_value=9999,
        required=False,
        allow_null=True,
        help_text="Pièces de la liste du client",
    )


class LaundryTicketInput(LaundryTicketDraft):
    gesture_id = serializers.UUIDField()


class LaundryTicketEdit(LaundryTicketDraft):
    version = serializers.IntegerField()


class LaundryPreviewLineSerializer(serializers.Serializer):
    unit_price = serializers.CharField()
    total = serializers.CharField()


class LaundryTicketPreviewSerializer(serializers.Serializer):
    currency = serializers.CharField()
    total_ht = serializers.CharField()
    total = serializers.CharField()
    lines = LaundryPreviewLineSerializer(many=True)
    promised_at = serializers.DateTimeField(allow_null=True, help_text="Vide : à saisir")
    after_departure = serializers.BooleanField()


class LaundryTicketRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    room = serializers.CharField()
    guest = serializers.CharField(allow_null=True, help_text="Vide pour qui ne remet pas le linge")
    pieces = serializers.IntegerField()
    express = serializers.BooleanField()
    promised_at = serializers.DateTimeField()
    late = serializers.BooleanField()
    unclaimed = serializers.BooleanField()
    storage = serializers.CharField()


class LaundryTicketLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    article_id = serializers.UUIDField()
    name = serializers.CharField()
    service = serializers.ChoiceField(choices=Service.choices)
    quantity = serializers.IntegerField()
    colour = serializers.CharField()
    brand = serializers.CharField()
    condition = serializers.CharField()
    unit_price = serializers.CharField(help_text="Supplément express compris")
    total = serializers.CharField(help_text="Taxes comprises")


class LaundryClaimSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    article = serializers.CharField()
    kind = serializers.ChoiceField(choices=Claim.Kind.choices)
    quantity = serializers.IntegerField()
    declaration = serializers.CharField()
    created_at = serializers.DateTimeField()
    created_by = serializers.CharField(allow_null=True)
    own = serializers.BooleanField(help_text="Déclarée par la personne connectée")
    outcome = serializers.ChoiceField(choices=Claim.Outcome.choices, allow_null=True)
    decision = serializers.CharField()
    amount = serializers.CharField(allow_null=True)
    limit = serializers.CharField(help_text="Réduction encore possible sur cette ligne")
    decided_at = serializers.DateTimeField(allow_null=True)
    decided_by = serializers.CharField(allow_null=True)


class LaundryPhotoSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    moment = serializers.ChoiceField(choices=TicketPhoto.Moment.choices)


class LaundryTicketSerializer(LaundryTicketRowSerializer):
    stay_id = serializers.UUIDField(allow_null=True)
    customer_id = serializers.UUIDField()
    departure = serializers.DateField(allow_null=True)
    after_departure = serializers.BooleanField()
    late_accepted = serializers.BooleanField()
    instructions = serializers.CharField()
    announced = serializers.IntegerField(allow_null=True)
    difference_answer = serializers.CharField()
    settlement = serializers.ChoiceField(choices=Ticket.Settlement.choices, allow_null=True)
    currency = serializers.CharField()
    total = serializers.CharField()
    invoice_id = serializers.UUIDField(allow_null=True)
    invoice = serializers.CharField(allow_null=True)
    due = serializers.CharField(allow_null=True, help_text="Reste à payer de la facture")
    leaving = serializers.ChoiceField(choices=Ticket.Leaving.choices, allow_null=True)
    leaving_note = serializers.CharField()
    lines = LaundryTicketLineSerializer(many=True)
    withdrawn = LaundryTicketLineSerializer(many=True, help_text="Lignes corrigées")
    claims = LaundryClaimSerializer(many=True)
    photos = LaundryPhotoSerializer(many=True)
    created_at = serializers.DateTimeField()
    created_by = serializers.CharField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    confirmed_by = serializers.CharField(allow_null=True)
    ready_at = serializers.DateTimeField(allow_null=True)
    ready_by = serializers.CharField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.CharField(allow_null=True)
    handed_to = serializers.CharField(allow_null=True)
    reason = serializers.CharField()
    version = serializers.IntegerField()


class LaundryTicketFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=Status.choices, required=False)
    ongoing = serializers.BooleanField(required=False, default=False)
    reservation = serializers.UUIDField(required=False)
    q = serializers.CharField(required=False, help_text="Numéro du ticket ou chambre")


class LaundryTicketVersion(serializers.Serializer):
    version = serializers.IntegerField()


class LaundryTicketConfirmInput(LaundryTicketVersion):
    settlement = serializers.ChoiceField(choices=Ticket.Settlement.choices)
    difference_answer = serializers.CharField(max_length=200, required=False, allow_blank=True)
    late_accepted = serializers.BooleanField(required=False, default=False)


class LaundryTicketPromiseInput(LaundryTicketVersion):
    promised_at = serializers.DateTimeField()
    late_accepted = serializers.BooleanField(required=False, default=False)


class LaundryTicketReadyInput(LaundryTicketVersion):
    counted = serializers.IntegerField(min_value=0, max_value=99_999)
    storage = serializers.CharField(max_length=60, required=False, allow_blank=True)


class LaundryTicketHandOverInput(LaundryTicketVersion):
    handed_to = serializers.CharField(max_length=150)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class LaundryTicketCorrectLine(LaundryTicketLineInput):
    unit_price = serializers.DecimalField(
        max_digits=16,
        decimal_places=2,
        min_value=0,
        required=False,
        allow_null=True,
        help_text="Vide : le prix du tarif",
    )


class LaundryTicketCorrectInput(LaundryTicketVersion):
    lines = LaundryTicketCorrectLine(many=True, max_length=50)
    reason = serializers.CharField(max_length=200)


class LaundryTicketLeavingInput(serializers.Serializer):
    leaving = serializers.ChoiceField(choices=Ticket.Leaving.choices)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class LaundryClaimInput(LaundryTicketVersion):
    line_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=Claim.Kind.choices)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    declaration = serializers.CharField(max_length=300)


class LaundryClaimDecisionInput(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=Claim.Outcome.choices)
    decision = serializers.CharField(max_length=300)
    amount = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True, min_value=0
    )


class LaundryPhotoInput(serializers.Serializer):
    file = serializers.FileField()


class TicketView(LaundryView):
    def rows(self):
        return (
            Ticket.objects.filter(establishment_id=self.establishment_id)
            .select_related("establishment", "customer", "invoice")
            .prefetch_related("lines")
        )

    def may(self, permission) -> bool:
        return self.rights.has(permission, self.establishment_id)

    def row(self, ticket) -> dict:
        unclaimed = ticket.status == Status.READY and ticket.ready_at <= tickets.unclaimed_since(
            self.establishment_id
        )
        return {
            "id": ticket.pk,
            "number": ticket.number,
            "status": ticket.status,
            "room": ticket.room,
            # Le nom, seulement à qui remet le linge (16.5).
            "guest": ticket.guest if self.may(HAND_OVER) else None,
            "pieces": tickets.pieces(ticket),
            "express": ticket.express,
            "promised_at": ticket.promised_at,
            "late": tickets.is_late(ticket),
            "unclaimed": unclaimed,
            "storage": ticket.storage,
        }

    def list_rows(self, page) -> list:
        return LaundryTicketRowSerializer([self.row(t) for t in page], many=True).data

    def shown(self, pk, status=200):
        ticket = self.rows().get(pk=pk)

        def figure(value):
            return None if value is None else str(money.quantize(value, ticket.currency))

        found = list(
            ticket.claims.select_related("line")
            .prefetch_related("line__claims")
            .order_by("created_at")
        )
        people = names(
            [
                ticket.created_by_id,
                ticket.confirmed_by_id,
                ticket.ready_by_id,
                ticket.closed_by_id,
                *(claim.created_by_id for claim in found),
                *(claim.decided_by_id for claim in found),
            ]
        )
        lines = [
            (
                line.withdrawn,
                {
                    "id": line.pk,
                    "article_id": line.article_id,
                    "name": line.name,
                    "service": line.service,
                    "quantity": line.quantity,
                    "colour": line.colour,
                    "brand": line.brand,
                    "condition": line.condition,
                    "unit_price": figure(line.unit_price),
                    "total": figure(line.total),
                },
            )
            for line in sorted(ticket.lines.all(), key=lambda line: line.position)
        ]
        result = {
            **self.row(ticket),
            "stay_id": ticket.stay_ref,
            "customer_id": ticket.customer_id,
            "departure": ticket.departure,
            "after_departure": tickets.beyond_departure(ticket),
            "late_accepted": ticket.late_accepted,
            "instructions": ticket.instructions,
            "announced": ticket.announced,
            "difference_answer": ticket.difference_answer,
            "settlement": ticket.settlement or None,
            "currency": ticket.currency,
            "total": figure(ticket.total),
            "invoice_id": ticket.invoice_id,
            "invoice": ticket.invoice.number if ticket.invoice_id else None,
            "due": figure(tickets.due(ticket)),
            "leaving": ticket.leaving or None,
            "leaving_note": ticket.leaving_note,
            "lines": [row for withdrawn, row in lines if not withdrawn],
            "withdrawn": [row for withdrawn, row in lines if withdrawn],
            "claims": [
                {
                    "id": claim.pk,
                    "article": f"{claim.line.name}",
                    "kind": claim.kind,
                    "quantity": claim.quantity,
                    "declaration": claim.declaration,
                    "created_at": claim.created_at,
                    "created_by": people.get(claim.created_by_id),
                    "own": claim.created_by_id == self.request.user.pk,
                    "outcome": claim.outcome or None,
                    "decision": claim.decision,
                    "amount": figure(claim.amount),
                    "limit": figure(claims.reducible(claim.line)),
                    "decided_at": claim.decided_at,
                    "decided_by": people.get(claim.decided_by_id),
                }
                for claim in found
            ],
            "photos": ticket.photos.order_by("created_at"),
            "created_at": ticket.created_at,
            "created_by": people.get(ticket.created_by_id),
            "confirmed_at": ticket.confirmed_at,
            "confirmed_by": people.get(ticket.confirmed_by_id),
            "ready_at": ticket.ready_at,
            "ready_by": people.get(ticket.ready_by_id),
            "closed_at": ticket.closed_at,
            "closed_by": people.get(ticket.closed_by_id),
            "handed_to": ticket.handed_to if self.may(HAND_OVER) else None,
            "reason": ticket.reason,
            "version": ticket.version,
        }
        return Response(LaundryTicketSerializer(result).data, status=status)


@headers
class TicketOptionsView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses=LaundryTicketOptionsSerializer)
    def get(self, request):
        found = {**tickets.options(self.establishment_id), "families": articles.families()}
        return Response(LaundryTicketOptionsSerializer(found).data)


QUERY = [OpenApiParameter("q", str, required=True)]


@headers
class TicketStaysView(LaundryView):
    """Clients installés, par numéro de chambre ou par nom."""

    required = {"GET": CREATE}

    @extend_schema(parameters=QUERY, responses=LaundryStaySerializer(many=True))
    def get(self, request):
        rows = tickets.find_stays(self.establishment_id, request.query_params.get("q", ""))
        return Response(LaundryStaySerializer(rows, many=True).data)


@headers
class TicketCustomersView(LaundryView):
    """Clients extérieurs, sans leur fiche : le nom et le numéro."""

    required = {"GET": CREATE}

    @extend_schema(parameters=QUERY, responses=LaundryCustomerSerializer(many=True))
    def get(self, request):
        rows = tickets.find_customers(request.query_params.get("q", ""))
        return Response(LaundryCustomerSerializer(rows, many=True).data)


@headers
class TicketPreviewView(LaundryView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryTicketPreviewInput, responses=LaundryTicketPreviewSerializer)
    def post(self, request):
        found = tickets.preview(self.establishment_id, **valid(LaundryTicketPreviewInput, request))
        return Response(LaundryTicketPreviewSerializer(found).data)


@headers
class TicketListView(TicketView):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(
        parameters=[LaundryTicketFilter, OpenApiParameter("page", int)],
        responses=LaundryTicketRowSerializer(many=True),
    )
    def get(self, request):
        data = asked(LaundryTicketFilter, request)
        rows = self.rows()
        if "status" in data:
            rows = rows.filter(status=data["status"])
        if "reservation" in data:
            rows = rows.filter(reservation_ref=data["reservation"])
        if query := data.get("q", "").strip():
            rows = rows.filter(number__icontains=query) | rows.filter(room__iexact=query)
        if data["ongoing"]:
            rows = rows.exclude(status__in=Ticket.OVER).order_by("promised_at", "pk")
        else:
            rows = rows.order_by("-created_at", "pk")
        return self.paged(request, rows, self.list_rows)

    @extend_schema(request=LaundryTicketInput, responses={201: LaundryTicketSerializer})
    def post(self, request):
        ticket = tickets.create(self.establishment_id, **valid(LaundryTicketInput, request))
        return self.shown(ticket.pk, 201)


@headers
class TicketDetailView(TicketView):
    required = {"GET": VIEW, "PUT": CREATE}

    @extend_schema(responses=LaundryTicketSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=LaundryTicketEdit, responses=LaundryTicketSerializer)
    def put(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketEdit, request)
        tickets.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class TicketConfirmView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryTicketConfirmInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketConfirmInput, request)
        tickets.confirm(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class TicketPromiseView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryTicketPromiseInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketPromiseInput, request)
        tickets.set_promise(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class TicketStartView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryTicketVersion, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        tickets.start(pk, expected_version=valid(LaundryTicketVersion, request)["version"])
        return self.shown(pk)


@headers
class TicketReadyView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryTicketReadyInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketReadyInput, request)
        tickets.ready(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class TicketBillView(TicketView):
    """Facture du Socle d'un ticket payé directement."""

    required = {"POST": HAND_OVER}

    @extend_schema(request=None, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        tickets.bill(pk)
        return self.shown(pk)


@headers
class TicketHandOverView(TicketView):
    required = {"POST": HAND_OVER}

    @extend_schema(request=LaundryTicketHandOverInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketHandOverInput, request)
        tickets.hand_over(
            pk, expected_version=data.pop("version"), may_adjust=self.may(ADJUST), **data
        )
        return self.shown(pk)


@headers
class TicketLeavingView(TicketView):
    """Le client part avant son linge : attendre, expédier ou garder."""

    required = {"POST": HAND_OVER}

    @extend_schema(request=LaundryTicketLeavingInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        tickets.set_leaving(pk, **valid(LaundryTicketLeavingInput, request))
        return self.shown(pk)


@headers
class TicketCorrectView(TicketView):
    required = {"POST": ADJUST}

    @extend_schema(request=LaundryTicketCorrectInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryTicketCorrectInput, request)
        tickets.correct(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class TicketCancelView(TicketView):
    """Un ticket confirmé, donc débité ou facturé, ne s'annule que par un responsable."""

    required = {"POST": CREATE}

    @extend_schema(request=LinenReasonInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        tickets.cancel(pk, may_adjust=self.may(ADJUST), **valid(LinenReasonInput, request))
        return self.shown(pk)


@headers
class TicketGiveUpView(TicketView):
    """Jamais réclamé : confié aux objets trouvés."""

    required = {"POST": ADJUST}

    @extend_schema(request=LinenReasonInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        tickets.give_up(pk, **valid(LinenReasonInput, request))
        return self.shown(pk)


@headers
class TicketClaimView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(request=LaundryClaimInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        self.here(Ticket, pk)
        data = valid(LaundryClaimInput, request)
        claims.declare(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class ClaimDecideView(TicketView):
    required = {"POST": ADJUST}

    @extend_schema(request=LaundryClaimDecisionInput, responses=LaundryTicketSerializer)
    def post(self, request, pk):
        claim = Claim.objects.get(pk=pk, ticket__establishment_id=self.establishment_id)
        claims.decide(claim.pk, **valid(LaundryClaimDecisionInput, request))
        return self.shown(claim.ticket_id)


# Photos et imprimés.


@headers
class TicketPhotosView(TicketView):
    required = {"POST": CREATE}

    @extend_schema(
        request={"multipart/form-data": LaundryPhotoInput}, responses=LaundryTicketSerializer
    )
    def post(self, request, pk):
        self.here(Ticket, pk)
        content = valid(LaundryPhotoInput, request)["file"].read(uploads.MAX_BYTES + 1)
        tickets.add_photo(pk, content)
        return self.shown(pk)


def _sent(body, name, content_type="application/pdf"):
    response = HttpResponse(body, content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = f'inline; filename="{name}"'
    return response


@headers
class TicketPhotoView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        photo = TicketPhoto.objects.select_related("file").get(
            pk=pk, ticket__establishment_id=self.establishment_id
        )
        return _sent(files.read(photo.file), photo.pk, photo.file.content_type)


@headers
class TicketSlipView(LaundryView):
    """Ticket à remettre au client. Il porte son nom : pour qui remet le linge."""

    required = {"GET": HAND_OVER}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        slip = slips.render_ticket(self.here(Ticket, pk))
        return _sent(slip["pdf"], slip["name"])


@headers
class TicketLabelsView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        slip = slips.render_labels(self.here(Ticket, pk))
        return _sent(slip["pdf"], slip["name"])
