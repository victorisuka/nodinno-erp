"""Factures, approbations et modèles : /api/v1/socle/… (spécifications du Socle, 11.1).

Une facture appartient à un établissement : on n'y accède que depuis celui-ci.
"""

import datetime

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiTypes,
    extend_schema,
    extend_schema_field,
)
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import LegalEntity
from apps.core.pagination import DefaultPagination
from apps.core.services import audit, files, logos

from . import pdf
from .models import ApprovalRequest, BillingGroup, DocumentTemplate, Invoice, InvoiceLine
from .services import documents, invoices, languages, money, payments
from .views import SocleView, headers, valid


class InvoiceLineTaxSerializer(serializers.Serializer):
    tax_code = serializers.CharField()
    tax_name = serializers.CharField()
    mode = serializers.CharField()
    rate = serializers.DecimalField(max_digits=18, decimal_places=4)
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)


class InvoiceLineSerializer(serializers.ModelSerializer):
    taxes = InvoiceLineTaxSerializer(many=True)
    credited_quantity = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceLine
        fields = [
            "id",
            "credited_quantity",
            "position",
            "label",
            "quantity",
            "unit",
            "unit_price",
            "discount_percent",
            "discount_amount",
            "family",
            "total_ht",
            "total_tax",
            "total",
            "taxes",
        ]

    def get_credited_quantity(self, line) -> str:
        """Déjà crédité par des avoirs : la saisie d'un avoir ne peut pas dépasser le reste."""
        if line.invoice.kind != Invoice.Kind.INVOICE:
            return "0"
        return str(invoices._credited_so_far(line)["quantity"])


class GroupPartSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.display_name")

    class Meta:
        model = Invoice
        fields = ["id", "number", "part_number", "customer_name", "total", "status"]


class BillingGroupSerializer(serializers.ModelSerializer):
    parts = serializers.SerializerMethodField()

    class Meta:
        model = BillingGroup
        fields = ["id", "mode", "currency", "original_total", "parts"]

    @extend_schema_field(GroupPartSerializer(many=True))
    def get_parts(self, group):
        rows = group.parts.select_related("customer").order_by("part_number")
        return GroupPartSerializer(rows, many=True).data


class CreditNoteRowSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invoice
        fields = ["id", "number", "issue_date", "total", "reason"]


class InvoiceRowSerializer(serializers.ModelSerializer):
    customer_name = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()
    paid = serializers.SerializerMethodField()
    balance_due = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = [
            "id",
            "kind",
            "status",
            "number",
            "customer_id",
            "customer_name",
            "currency",
            "total",
            "issue_date",
            "due_date",
            "overdue",
            "paid",
            "balance_due",
            "created_at",
        ]

    def get_customer_name(self, invoice) -> str:
        return invoice.customer_snapshot.get("name") or invoice.customer.display_name

    def get_paid(self, invoice) -> str:
        return str(money.quantize(payments.paid(invoice), invoice.currency))

    def get_balance_due(self, invoice) -> str:
        return str(money.quantize(payments.balance_due(invoice), invoice.currency))

    def get_overdue(self, invoice) -> bool:
        """En retard : un calcul, pas un état (section 5.2)."""
        return bool(
            invoice.due_date
            and invoice.status in (Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID)
            and invoice.due_date < timezone.localdate()
        )


class InvoiceSerializer(InvoiceRowSerializer):
    lines = serializers.SerializerMethodField()
    discount_needed = serializers.SerializerMethodField()
    approval = serializers.SerializerMethodField()
    original_number = serializers.CharField(source="original_invoice.number", default=None)
    group = serializers.SerializerMethodField()
    credited = serializers.SerializerMethodField()
    credit_notes = serializers.SerializerMethodField()

    class Meta(InvoiceRowSerializer.Meta):
        fields = [
            *InvoiceRowSerializer.Meta.fields,
            "establishment_id",
            "legal_entity_id",
            "language",
            "main_currency",
            "exchange_rate",
            "total_ht",
            "total_tax",
            "customer_snapshot",
            "legal_snapshot",
            "template_version",
            "certification_status",
            "certification_id",
            "pdf_status",
            "backdate_reason",
            "origin_type",
            "origin_id",
            "internal_notes",
            "version",
            "lines",
            "discount_needed",
            "approval",
            "reason",
            "original_invoice_id",
            "original_number",
            "credited",
            "credit_notes",
            "part_number",
            "group",
        ]

    @extend_schema_field(BillingGroupSerializer(allow_null=True))
    def get_group(self, invoice):
        if not invoice.billing_group_id:
            return None
        return BillingGroupSerializer(invoice.billing_group).data

    def get_credited(self, invoice) -> str:
        return str(money.quantize(payments.credited(invoice), invoice.currency))

    @extend_schema_field(CreditNoteRowSerializer(many=True))
    def get_credit_notes(self, invoice):
        rows = Invoice.objects.filter(original_invoice=invoice, kind=Invoice.Kind.CREDIT_NOTE)
        rows = rows.exclude(status=Invoice.Status.DRAFT).order_by("number_value")
        return CreditNoteRowSerializer(rows, many=True).data

    @extend_schema_field(InvoiceLineSerializer(many=True))
    def get_lines(self, invoice):
        rows = invoice.lines.order_by("position").prefetch_related("taxes")
        return InvoiceLineSerializer(rows, many=True).data

    def get_discount_needed(self, invoice) -> str:
        return str(invoices.required_discount(invoice))

    def get_approval(self, invoice) -> str | None:
        latest = (
            ApprovalRequest.objects.filter(kind=invoices.DISCOUNT, object_id=invoice.pk)
            .order_by("-created_at")
            .first()
        )
        return latest.status if latest else None


class InvoiceLineInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    quantity = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    unit = serializers.CharField(max_length=20, required=False, allow_blank=True)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    discount_percent = serializers.DecimalField(
        max_digits=7, decimal_places=4, required=False, min_value=0, max_value=100
    )
    discount_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, min_value=0
    )
    family = serializers.CharField(max_length=40, required=False, allow_blank=True)


class InvoiceInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    language = serializers.CharField(max_length=10, required=False, allow_blank=True)
    internal_notes = serializers.CharField(required=False, allow_blank=True)
    lines = InvoiceLineInput(many=True, required=False)


class InvoiceEdit(serializers.Serializer):
    version = serializers.IntegerField()
    customer_id = serializers.UUIDField(required=False)
    currency = serializers.CharField(max_length=3, required=False)
    language = serializers.CharField(max_length=10, required=False)
    internal_notes = serializers.CharField(required=False, allow_blank=True)
    lines = InvoiceLineInput(many=True, required=False)


class IssueInput(serializers.Serializer):
    issue_date = serializers.DateField(required=False)
    backdate_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ApprovalInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class DecisionInput(serializers.Serializer):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class ApprovalSerializer(serializers.ModelSerializer):
    invoice = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalRequest
        fields = ["id", "kind", "object_id", "value", "reason", "status", "created_at", "invoice"]

    def get_invoice(self, request) -> str:
        invoice = Invoice.objects.filter(pk=request.object_id).first()
        return "" if invoice is None else invoice.customer.display_name


class ContinuitySerializer(serializers.Serializer):
    establishment_id = serializers.UUIDField()
    kind = serializers.CharField()
    period = serializers.CharField()
    count = serializers.IntegerField()
    first = serializers.IntegerField()
    last = serializers.IntegerField()
    missing = serializers.ListField(child=serializers.IntegerField())


class TemplateContent(serializers.Serializer):
    header = serializers.CharField(required=False, allow_blank=True, max_length=500)
    footer = serializers.CharField(required=False, allow_blank=True, max_length=500)
    bank_details = serializers.CharField(required=False, allow_blank=True, max_length=500)
    conditions = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    thanks = serializers.CharField(required=False, allow_blank=True, max_length=300)
    color = serializers.RegexField(r"^#[0-9a-fA-F]{6}$", required=False, allow_blank=True)


class TemplateSerializer(serializers.ModelSerializer):
    content = TemplateContent()

    class Meta:
        model = DocumentTemplate
        fields = [
            "id",
            "legal_entity_id",
            "doc_type",
            "language",
            "version",
            "content",
            "created_at",
        ]


class TemplateInput(serializers.Serializer):
    legal_entity_id = serializers.UUIDField()
    doc_type = serializers.ChoiceField(
        choices=[*Invoice.Kind.choices, *documents.MODULE_TYPES],
        required=False,
    )
    language = serializers.CharField(max_length=10, required=False)
    content = TemplateContent()


def scoped(view):
    """Factures de l'établissement de l'en-tête seulement."""
    return Invoice.objects.filter(establishment_id=view.establishment_id)


@headers
class InvoiceListView(SocleView):
    required = {"GET": "invoice.view", "POST": "invoice.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("kind", str),
            OpenApiParameter("customer", str),
            OpenApiParameter("q", str),
            OpenApiParameter("from", str),
            OpenApiParameter("to", str),
            OpenApiParameter("overdue", bool),
            OpenApiParameter("page", int),
        ],
        responses=InvoiceRowSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        rows = scoped(self).select_related("customer")
        if params.get("kind"):
            rows = rows.filter(kind=params["kind"])
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("customer"):
            rows = rows.filter(customer_id=params["customer"])
        if params.get("q"):
            rows = rows.filter(Q(number__icontains=params["q"]))
        if params.get("from"):
            rows = rows.filter(issue_date__gte=params["from"])
        if params.get("to"):
            rows = rows.filter(issue_date__lte=params["to"])
        if params.get("overdue") in ("1", "true"):
            rows = rows.filter(
                status__in=[Invoice.Status.ISSUED, Invoice.Status.PARTIALLY_PAID],
                due_date__lt=timezone.localdate(),
            )
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(
            rows.order_by("-issue_date", "-number_value", "-created_at"), request, view=self
        )
        return paginator.get_paginated_response(InvoiceRowSerializer(page, many=True).data)

    @extend_schema(request=InvoiceInput, responses={201: InvoiceSerializer})
    def post(self, request):
        data = valid(InvoiceInput, request)
        data["lines"] = [dict(line) for line in data.get("lines", [])]
        invoice = invoices.create_draft(establishment_id=self.establishment_id, **data)
        return Response(InvoiceSerializer(invoice).data, status=201)


@headers
class InvoiceDetailView(SocleView):
    required = {"GET": "invoice.view", "PATCH": "invoice.create", "DELETE": "invoice.create"}

    @extend_schema(responses=InvoiceSerializer)
    def get(self, request, pk):
        return Response(InvoiceSerializer(scoped(self).get(pk=pk)).data)

    @extend_schema(request=InvoiceEdit, responses=InvoiceSerializer)
    def patch(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(InvoiceEdit, request, partial=True)
        version = data.pop("version", None)
        if "lines" in data:
            data["lines"] = [dict(line) for line in data["lines"]]
        invoice = invoices.update_draft(
            pk, expected_version=-1 if version is None else version, **data
        )
        return Response(InvoiceSerializer(invoice).data)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        scoped(self).get(pk=pk)
        invoices.delete_draft(pk)
        return Response(status=204)


@headers
class IssueInvoiceView(SocleView):
    required = {"POST": "invoice.issue"}

    @extend_schema(request=IssueInput, responses=InvoiceSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(IssueInput, request)
        invoice = invoices.issue(
            pk,
            held=self.rights,
            issue_date=data.get("issue_date"),
            backdate_reason=data.get("backdate_reason", ""),
            may_backdate=self.rights.has("invoice.backdate", self.establishment_id),
        )
        return Response(InvoiceSerializer(invoice).data)


@headers
class InvoicePdfView(SocleView):
    """Le fichier conservé, jamais un nouveau rendu (RG-DOC-01)."""

    required = {"GET": "invoice.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        invoice = scoped(self).get(pk=pk)
        if invoice.certification_status in (
            Invoice.Certification.PENDING,
            Invoice.Certification.FAILED,
        ):
            # RG-FAC-13 : la pièce ne part chez le client qu'après certification.
            return Response(
                {
                    "code": "FACTURE_NON_CERTIFIEE",
                    "message": "La facture n'est pas encore certifiée : elle ne peut pas partir.",
                },
                status=409,
            )
        if invoice.pdf_id is None:
            return Response(
                {"code": "PDF_EN_COURS", "message": "Le PDF est en cours de génération."},
                status=409,
            )
        content = files.read(invoice.pdf)
        response = HttpResponse(content, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{invoice.number}.pdf"'
        return response


@headers
class ContinuityView(SocleView):
    """Rapport de continuité des numéros de l'établissement (section 5.4)."""

    required = {"GET": "invoice.view"}

    @extend_schema(responses=ContinuitySerializer(many=True))
    def get(self, request):
        report = invoices.continuity(self.establishment_id)
        return Response(ContinuitySerializer(report, many=True).data)


@headers
class RequestApprovalView(SocleView):
    required = {"POST": "invoice.create"}

    @extend_schema(request=ApprovalInput, responses={201: ApprovalSerializer})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        approval = invoices.request_approval(
            pk, user_id=request.user.pk, held=self.rights, **valid(ApprovalInput, request)
        )
        return Response(ApprovalSerializer(approval).data, status=201)


@headers
class ApprovalListView(SocleView):
    """Demandes en attente sur les factures de l'établissement."""

    required = {"GET": "invoice.discount"}

    @extend_schema(responses=ApprovalSerializer(many=True))
    def get(self, request):
        ids = scoped(self).values("id")
        rows = ApprovalRequest.objects.filter(
            kind=invoices.DISCOUNT, object_id__in=ids, status=ApprovalRequest.Status.PENDING
        ).order_by("created_at")
        return Response(ApprovalSerializer(rows, many=True).data)


class _DecisionView(SocleView):
    required = {"POST": "invoice.discount"}
    approve: bool

    @extend_schema(request=DecisionInput, responses=ApprovalSerializer)
    def post(self, request, pk):
        approval = ApprovalRequest.objects.get(pk=pk)
        scoped(self).get(pk=approval.object_id)
        approval = invoices.decide(
            pk,
            user_id=request.user.pk,
            held=self.rights,
            approve=self.approve,
            **valid(DecisionInput, request),
        )
        return Response(ApprovalSerializer(approval).data)


@headers
class ApproveView(_DecisionView):
    approve = True


@headers
class RefuseView(_DecisionView):
    approve = False


@headers
class TemplateListView(SocleView):
    """Chaque enregistrement crée une version ; une pièce émise garde la sienne."""

    required = {"GET": "document_template.manage", "POST": "document_template.manage"}

    @extend_schema(responses=TemplateSerializer(many=True))
    def get(self, request):
        rows = DocumentTemplate.objects.order_by(
            "legal_entity_id", "doc_type", "language", "-version"
        )
        latest, seen = [], set()
        for row in rows:
            key = (row.legal_entity_id, row.doc_type, row.language)
            if key not in seen:
                seen.add(key)
                latest.append(row)
        return Response(TemplateSerializer(latest, many=True).data)

    @extend_schema(request=TemplateInput, responses={201: TemplateSerializer})
    def post(self, request):
        data = valid(TemplateInput, request)
        entity = LegalEntity.objects.get(pk=data["legal_entity_id"])
        doc_type = data.get("doc_type") or Invoice.Kind.INVOICE
        language = languages.code(data.get("language"))
        current = (
            DocumentTemplate.objects.filter(
                legal_entity=entity, doc_type=doc_type, language=language
            )
            .order_by("-version")
            .first()
        )
        template = DocumentTemplate.objects.create(
            legal_entity=entity,
            doc_type=doc_type,
            language=language,
            version=(current.version + 1) if current else 1,
            content=dict(data["content"]),
        )
        audit.record(
            "document_template.publish",
            template,
            before=None if current is None else {"version": current.version},
            after={"version": template.version},
        )
        return Response(TemplateSerializer(template).data, status=201)


@headers
class TemplatePreviewView(SocleView):
    """Aperçu avec des données d'exemple, avant publication (section 8.1)."""

    required = {"POST": "document_template.manage"}

    @extend_schema(request=TemplateInput, responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def post(self, request):
        data = valid(TemplateInput, request)
        entity = LegalEntity.objects.get(pk=data["legal_entity_id"])
        sample = Invoice(
            kind="facture",
            number="EXEMPLE-0001",
            language=languages.code(data.get("language")),
            currency=self.establishment().main_currency or "USD",
            issue_date=datetime.date.today(),
            due_date=datetime.date.today() + datetime.timedelta(days=30),
            legal_snapshot=invoices._snapshot_entity(entity),
            customer_snapshot={
                "number": "C000000",
                "name": "Client d'exemple",
                "tax_identifiers": [],
            },
        )
        logo = logos.read(self.establishment().logo_id)
        content = pdf.render_invoice(sample, dict(data["content"]), logo=logo, sample=True)
        return HttpResponse(content, content_type="application/pdf")

    def establishment(self):
        from apps.core.models import Establishment

        return Establishment.objects.get(pk=self.establishment_id)


class CreditLineInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)


class CreditNoteInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    # Sans lignes : tout ce qui reste à créditer (avoir total).
    lines = CreditLineInput(many=True, required=False)


@headers
class CreditNoteView(SocleView):
    """E48 : avoir sur une facture émise (section 5.6)."""

    required = {"POST": "credit_note.create"}

    @extend_schema(request=CreditNoteInput, responses={201: InvoiceSerializer})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(CreditNoteInput, request)
        lines = data.get("lines")
        note = invoices.credit(
            pk,
            reason=data["reason"],
            lines=None if lines is None else [dict(line) for line in lines],
        )
        return Response(InvoiceSerializer(note).data, status=201)


@headers
class RetryCertificationView(SocleView):
    """Relance une certification échouée (RG-FAC-13)."""

    required = {"POST": "invoice.issue"}

    @extend_schema(request=None, responses=InvoiceSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        invoice = invoices.retry_certification(pk)
        return Response(InvoiceSerializer(invoice).data)


class SplitPartInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    line_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    percent = serializers.DecimalField(max_digits=7, decimal_places=4, required=False)


class SplitInput(serializers.Serializer):
    mode = serializers.ChoiceField(choices=BillingGroup.Mode.choices)
    parts = SplitPartInput(many=True)
    issue_date = serializers.DateField(required=False)
    backdate_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class SplitPreviewPartSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField()
    total_ht = serializers.CharField()
    total = serializers.CharField()
    lines = serializers.ListField(child=serializers.DictField())


def _parts(data):
    return [
        {
            "customer_id": p["customer_id"],
            "line_ids": [str(i) for i in p.get("line_ids") or []],
            "percent": p.get("percent"),
        }
        for p in data["parts"]
    ]


@headers
class SplitPreviewView(SocleView):
    """Aperçu de la répartition (E47) : rien n'est enregistré."""

    required = {"POST": "invoice.view"}

    @extend_schema(request=SplitInput, responses=SplitPreviewPartSerializer(many=True))
    def post(self, request, pk):
        invoice = scoped(self).get(pk=pk)
        data = valid(SplitInput, request)
        plan = invoices.split_preview(pk, mode=data["mode"], parts=_parts(data))
        code = invoice.currency
        return Response(
            [
                {
                    "customer_id": part["customer"].pk,
                    "customer_name": part["customer"].display_name,
                    "total_ht": str(money.quantize(part["total_ht"], code)),
                    "total": str(money.quantize(part["total"], code)),
                    "lines": [
                        {
                            "label": spec["line"].label,
                            "quantity": f"{spec['quantity'].normalize():f}",
                            "total": str(money.quantize(spec["total"], code)),
                        }
                        for spec in part["lines"]
                    ],
                }
                for part in plan
            ]
        )


@headers
class SplitIssueView(SocleView):
    """Émet une facture par payeur, reliées par un groupe (section 5.5)."""

    required = {"POST": "invoice.issue"}

    @extend_schema(request=SplitInput, responses={201: BillingGroupSerializer})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(SplitInput, request)
        group = invoices.issue_split(
            pk,
            mode=data["mode"],
            parts=_parts(data),
            held=self.rights,
            issue_date=data.get("issue_date"),
            backdate_reason=data.get("backdate_reason", ""),
            may_backdate=self.rights.has("invoice.backdate", self.establishment_id),
        )
        return Response(BillingGroupSerializer(group).data, status=201)
