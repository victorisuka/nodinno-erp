"""Contrats, avenants, pièces du dossier et échéances : écrans E217 à E219."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.models import LegalEntity
from apps.core.services import files, uploads
from apps.socle.models import Currency

from . import pdf
from .models import (
    Contract,
    ContractKind,
    ContractVersion,
    DocumentTemplate,
    EmployeeDocument,
)
from .services import common, contracts, deadlines, papers, templates
from .views import EDIT, HrVersionFilter, HrView, asked, headers, named, valid

VIEW, CREATE, SIGN, TERMINATE, SALARY = (
    contracts.VIEW,
    contracts.CREATE,
    contracts.SIGN,
    contracts.TERMINATE,
    contracts.SALARY,
)
EMPLOYEE = "employee.view"


def sent(stored, content, name):
    """Fichier remis tel quel : ni deviné, ni gardé par le navigateur."""
    response = HttpResponse(content, content_type=stored.content_type if stored else name[1])
    filename = name if stored else name[0]
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


# Formes.


class HrSalarySerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.RegexField(r"^[A-Za-z]{3}$")
    frequency = serializers.ChoiceField(choices=contracts.FREQUENCIES)


class HrSalaryShownSerializer(serializers.Serializer):
    salary = HrSalarySerializer(allow_null=True)


class HrTermsInput(serializers.Serializer):
    position_id = serializers.UUIDField()
    category = serializers.CharField(max_length=60, required=False, allow_blank=True)
    weekly_hours = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )
    weekly_days = serializers.DecimalField(
        max_digits=3, decimal_places=1, required=False, allow_null=True
    )
    salary = HrSalarySerializer(
        required=False, allow_null=True, help_text="Absent : inchangé. Nul : retiré."
    )


class HrContractInput(HrTermsInput):
    kind = serializers.ChoiceField(choices=ContractKind.choices)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(required=False, allow_null=True)
    trial_length = serializers.IntegerField(
        min_value=0, max_value=1000, required=False, allow_null=True
    )
    trial_unit = serializers.ChoiceField(choices=Contract.TrialUnit.choices, required=False)
    family_separated = serializers.BooleanField(required=False, default=False)
    needs_permit = serializers.BooleanField(required=False, default=False)
    renews_id = serializers.UUIDField(required=False, allow_null=True)


class HrContractCreateInput(HrContractInput):
    legal_entity_id = serializers.UUIDField()


class HrContractEditInput(HrContractInput):
    version = serializers.IntegerField()


class HrAmendInput(HrTermsInput):
    version = serializers.IntegerField()
    effective_on = serializers.DateField()
    reason = serializers.CharField(max_length=300)


class HrSignInput(serializers.Serializer):
    version = serializers.IntegerField()
    signed_on = serializers.DateField()
    override_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    file = serializers.FileField(required=False)


class HrAttachInput(serializers.Serializer):
    version = serializers.IntegerField()
    file = serializers.FileField()


class HrSuspendInput(serializers.Serializer):
    version = serializers.IntegerField()
    day = serializers.DateField()


class HrTerminateInput(serializers.Serializer):
    version = serializers.IntegerField()
    ended_on = serializers.DateField(allow_null=True, help_text="Vide : retirer la fin annoncée")
    end_reason = serializers.ChoiceField(
        choices=Contract.EndReason.choices, required=False, allow_blank=True
    )


class HrContractIssueSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    blocking = serializers.BooleanField(help_text="Aucun motif ne permet de passer outre")


class HrContractVersionSerializer(serializers.ModelSerializer):
    position = serializers.CharField(source="position.name")
    has_salary = serializers.SerializerMethodField()
    has_file = serializers.SerializerMethodField()
    signed_by = serializers.SerializerMethodField()

    class Meta:
        model = ContractVersion
        fields = [
            "id",
            "number",
            "effective_on",
            "position_id",
            "position",
            "category",
            "weekly_hours",
            "weekly_days",
            "has_salary",
            "reason",
            "signed_on",
            "signed_by",
            "has_file",
            "version",
        ]

    def get_has_salary(self, row) -> bool:
        return bool(row.salary_encrypted)

    def get_has_file(self, row) -> bool:
        return row.file_id is not None

    def get_signed_by(self, row) -> str:
        return named(row.signed_by)


class HrSuspensionSerializer(serializers.Serializer):
    starts_on = serializers.DateField()
    resumed_on = serializers.DateField(allow_null=True)


class HrContractRowSerializer(serializers.ModelSerializer):
    legal_entity = serializers.CharField(source="legal_entity.legal_name")
    position = serializers.SerializerMethodField()

    class Meta:
        model = Contract
        fields = [
            "id",
            "legal_entity",
            "kind",
            "position",
            "starts_on",
            "ends_on",
            "status",
            "signed_on",
            "ended_on",
            "end_reason",
        ]

    def get_position(self, row) -> str:
        return contracts.terms(row, common.today()).position.name


class HrContractSerializer(HrContractRowSerializer):
    employee = serializers.CharField(source="employee.__str__")
    current_version_id = serializers.SerializerMethodField(
        help_text="Conditions en vigueur aujourd'hui"
    )
    versions = serializers.SerializerMethodField()
    suspensions = HrSuspensionSerializer(many=True)

    class Meta(HrContractRowSerializer.Meta):
        fields = [
            *HrContractRowSerializer.Meta.fields,
            "employee_id",
            "employee",
            "legal_entity_id",
            "country",
            "reason",
            "trial_length",
            "trial_unit",
            "trial_ends_on",
            "family_separated",
            "needs_permit",
            "renews_id",
            "parallel",
            "override_codes",
            "override_reason",
            "current_version_id",
            "versions",
            "suspensions",
            "version",
        ]
        extra_kwargs = {"override_codes": {"help_text": "Contrôles passés outre"}}

    def get_current_version_id(self, row) -> str:
        return str(contracts.terms(row, common.today()).pk)

    def get_versions(self, row) -> HrContractVersionSerializer(many=True):
        rows = sorted(row.versions.all(), key=lambda v: v.number)
        return HrContractVersionSerializer(rows, many=True).data


# Contrats.


class ContractView(HrView):
    def contract(self, pk, code=VIEW) -> Contract:
        """Contrat d'un dossier et d'une société que la personne suit ; sinon 404."""
        return contracts.visible(self.rights, code).get(pk=pk)

    def conditions(self, pk, code=VIEW) -> ContractVersion:
        row = ContractVersion.objects.select_related("contract__employee", "position").get(pk=pk)
        self.contract(row.contract_id, code)
        return row

    def paid(self, data) -> dict:
        """Saisir un salaire demande aussi le droit de le lire."""
        if "salary" in data:
            self.no_support(SALARY)
            self.allowed(SALARY)
            data["salary"] = data["salary"] and dict(data["salary"])
        return data

    def shown(self, pk, status=200):
        row = (
            Contract.objects.select_related("legal_entity", "employee")
            .prefetch_related("versions__position", "versions__signed_by", "suspensions")
            .get(pk=pk)
        )
        return Response(HrContractSerializer(row).data, status=status)


@headers
class ContractListView(ContractView):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(responses=HrContractRowSerializer(many=True))
    def get(self, request, pk):
        employee = self.employee(pk, VIEW)
        rows = (
            contracts.visible(self.rights)
            .filter(employee=employee)
            .select_related("legal_entity")
            .prefetch_related("versions__position")
            .order_by("-starts_on", "-created_at")
        )
        return Response(HrContractRowSerializer(rows, many=True).data)

    @extend_schema(request=HrContractCreateInput, responses={201: HrContractSerializer})
    def post(self, request, pk):
        employee = self.employee(pk, CREATE)
        data = self.paid(valid(HrContractCreateInput, request))
        return self.shown(contracts.prepare(employee.pk, self.rights, **data).pk, 201)


@headers
class ContractDetailView(ContractView):
    required = {"GET": VIEW, "PATCH": CREATE}

    @extend_schema(responses=HrContractSerializer)
    def get(self, request, pk):
        self.contract(pk)
        return self.shown(pk)

    @extend_schema(request=HrContractEditInput, responses=HrContractSerializer)
    def patch(self, request, pk):
        self.contract(pk, CREATE)
        data = self.paid(valid(HrContractEditInput, request))
        contracts.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


class HrCheckFilter(serializers.Serializer):
    signed_on = serializers.DateField(required=False, help_text="Aujourd'hui par défaut")


@headers
class ContractCheckView(ContractView):
    """Ce qui s'oppose à la signature, avant de la demander."""

    required = {"GET": VIEW}

    @extend_schema(parameters=[HrCheckFilter], responses=HrContractIssueSerializer(many=True))
    def get(self, request, pk):
        contract = self.contract(pk)
        if contract.signed_on:
            raise Refused(contracts.FROZEN, code="CONTRAT_FIGE")
        found = contracts.issues(
            contract, asked(HrCheckFilter, request).get("signed_on") or common.today()
        )
        return Response(HrContractIssueSerializer(found, many=True).data)


def _signed_values(request) -> dict:
    data = valid(HrSignInput, request)
    upload = data.pop("file", None)
    data["content"] = upload.read(uploads.MAX_BYTES + 1) if upload else None
    data["expected_version"] = data.pop("version")
    return data


@headers
class ContractSignView(ContractView):
    required = {"POST": SIGN}
    parser_classes = [MultiPartParser]

    @extend_schema(request={"multipart/form-data": HrSignInput}, responses=HrContractSerializer)
    def post(self, request, pk):
        self.contract(pk, SIGN)
        contracts.sign(pk, **_signed_values(request))
        return self.shown(pk)


@headers
class ContractAmendmentView(ContractView):
    """Avenant en préparation : un seul à la fois."""

    required = {"PUT": CREATE, "DELETE": CREATE}

    @extend_schema(request=HrAmendInput, responses=HrContractSerializer)
    def put(self, request, pk):
        self.contract(pk, CREATE)
        data = self.paid(valid(HrAmendInput, request))
        contracts.amend(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(parameters=[HrVersionFilter], responses={204: None})
    def delete(self, request, pk):
        self.contract(pk, CREATE)
        contracts.drop_amendment(pk, expected_version=asked(HrVersionFilter, request)["version"])
        return Response(status=204)


@headers
class ContractAmendmentSignView(ContractView):
    required = {"POST": SIGN}
    parser_classes = [MultiPartParser]

    @extend_schema(request={"multipart/form-data": HrSignInput}, responses=HrContractSerializer)
    def post(self, request, pk):
        self.contract(pk, SIGN)
        data = _signed_values(request)
        data.pop("override_reason", None)
        contracts.sign_amendment(pk, **data)
        return self.shown(pk)


@headers
class ContractSuspendView(ContractView):
    required = {"POST": TERMINATE}

    @extend_schema(request=HrSuspendInput, responses=HrContractSerializer)
    def post(self, request, pk):
        self.contract(pk, TERMINATE)
        data = valid(HrSuspendInput, request)
        contracts.suspend(pk, expected_version=data["version"], starts_on=data["day"])
        return self.shown(pk)


@headers
class ContractResumeView(ContractView):
    required = {"POST": TERMINATE}

    @extend_schema(request=HrSuspendInput, responses=HrContractSerializer)
    def post(self, request, pk):
        self.contract(pk, TERMINATE)
        data = valid(HrSuspendInput, request)
        contracts.resume(pk, expected_version=data["version"], resumed_on=data["day"])
        return self.shown(pk)


@headers
class ContractTerminateView(ContractView):
    required = {"POST": TERMINATE}

    @extend_schema(request=HrTerminateInput, responses=HrContractSerializer)
    def post(self, request, pk):
        self.contract(pk, TERMINATE)
        data = valid(HrTerminateInput, request)
        contracts.terminate(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class ContractAbandonView(ContractView):
    required = {"POST": CREATE}

    @extend_schema(request=HrVersionFilter, responses=HrContractSerializer)
    def post(self, request, pk):
        row = self.contract(pk, CREATE)
        if row.signed_on:  # Défaire une signature revient à qui peut signer.
            self.allowed(SIGN)
        contracts.abandon(pk, expected_version=valid(HrVersionFilter, request)["version"])
        return self.shown(pk)


@headers
class ContractSalaryView(ContractView):
    """Masqué partout ailleurs ; chaque affichage est journalisé (12.3)."""

    required = {"POST": SALARY}

    @extend_schema(request=None, responses=HrSalaryShownSerializer)
    def post(self, request, pk):
        self.no_support(SALARY)
        body = {"salary": contracts.salary(self.conditions(pk, SALARY))}
        return Response(HrSalaryShownSerializer(body).data)


@headers
class ContractFileView(ContractView):
    """Version signée. Elle porte souvent le salaire : elle demande le même droit."""

    required = {"GET": SALARY, "POST": SIGN}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        self.no_support(SALARY)
        row = self.conditions(pk, SALARY)
        if row.file is None:
            return Response(status=204)
        contracts.opened(row)
        extension = uploads.EXTENSIONS[row.file.content_type]
        return sent(row.file, files.read(row.file), f"contrat-{row.number}{extension}")

    @extend_schema(request={"multipart/form-data": HrAttachInput}, responses=HrContractSerializer)
    def post(self, request, pk):
        row = self.conditions(pk, SIGN)
        data = valid(HrAttachInput, request)
        contracts.attach(
            pk,
            expected_version=data["version"],
            content=data["file"].read(uploads.MAX_BYTES + 1),
        )
        return self.shown(row.contract_id)


class FilledView(ContractView):
    def filled(self, contract, version, target):
        """PDF rempli à la demande, sous les droits des champs que le modèle utilise."""
        template = templates.of(contract.country, target)
        for code in templates.needs(template):
            self.no_support(code)
            self.allowed(code)
            self.employee(contract.employee_id, code)
        body = templates.fill(template, contract, version)
        name = (f"{target}-{contract.employee.number}.pdf", "application/pdf")
        return sent(None, pdf.render(template.title, body), name)


@headers
class ContractDocumentView(FilledView):
    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        version = self.conditions(pk)
        target = DocumentTemplate.Target.AMENDMENT if version.number > 1 else version.contract.kind
        return self.filled(version.contract, version, target)


@headers
class ContractCertificateView(FilledView):
    """Attestation d'emploi, d'après le contrat signé (14.2)."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        contract = self.contract(pk)
        if contract.status not in contracts.RUNNING:
            raise Refused("Ce contrat n'est pas en cours.", code="CONTRAT_INACTIF")
        version = contracts.terms(contract, common.today())
        return self.filled(contract, version, DocumentTemplate.Target.EMPLOYMENT)


# Choix du formulaire.


class HrEntityOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(source="legal_name")
    currency = serializers.CharField(source="accounting_currency")


class HrContractOptionsSerializer(serializers.Serializer):
    legal_entities = HrEntityOptionSerializer(many=True)
    currencies = serializers.ListField(child=serializers.CharField())


@headers
class ContractOptionsView(HrView):
    required = {"GET": VIEW}

    @extend_schema(responses=HrContractOptionsSerializer)
    def get(self, request):
        rows = list(
            contracts.entities(self.rights, CREATE)
            .filter(status=LegalEntity.Status.ACTIVE)
            .order_by("legal_name")
        )
        known = set(Currency.objects.values_list("code", flat=True))
        body = {
            "legal_entities": rows,
            "currencies": sorted(known | {row.accounting_currency for row in rows}),
        }
        return Response(HrContractOptionsSerializer(body).data)


# Pièces du dossier.


class EmployeeDocumentSerializer(serializers.ModelSerializer):
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeDocument
        fields = ["id", "category", "name", "issued_on", "expires_on", "added_by", "created_at"]

    def get_added_by(self, row) -> str:
        return named(row.added_by)


class EmployeeDocumentListSerializer(serializers.Serializer):
    categories = serializers.ListField(
        child=serializers.ChoiceField(choices=EmployeeDocument.Category.choices),
        help_text="Catégories que la personne connectée peut lire",
    )
    documents = EmployeeDocumentSerializer(many=True)


class EmployeeDocumentInput(serializers.Serializer):
    category = serializers.ChoiceField(choices=EmployeeDocument.Category.choices)
    name = serializers.CharField(max_length=120)
    issued_on = serializers.DateField(required=False, allow_null=True)
    expires_on = serializers.DateField(required=False, allow_null=True)
    file = serializers.FileField()


class PaperView(HrView):
    def categories(self, employee) -> list[str]:
        """Le support ne lit aucune pièce d'une personne."""
        return [] if self.support is not None else papers.readable(self.rights, employee)

    def paper(self, pk) -> EmployeeDocument:
        row = EmployeeDocument.objects.select_related("employee", "file").get(pk=pk)
        self.employee(row.employee_id)
        if row.category not in self.categories(row.employee):
            self.deny(self.membership, papers.READS[row.category])
        return row

    def shown(self, employee, status=200):
        seen = self.categories(employee)
        rows = employee.documents.filter(category__in=seen).select_related("added_by")
        body = {"categories": seen, "documents": rows.order_by("category", "-created_at")}
        return Response(EmployeeDocumentListSerializer(body).data, status=status)


@headers
class EmployeeDocumentsView(PaperView):
    required = {"GET": EMPLOYEE, "POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(responses=EmployeeDocumentListSerializer)
    def get(self, request, pk):
        return self.shown(self.employee(pk))

    @extend_schema(
        request={"multipart/form-data": EmployeeDocumentInput},
        responses={201: EmployeeDocumentListSerializer},
    )
    def post(self, request, pk):
        employee = self.employee(pk, EDIT)
        data = valid(EmployeeDocumentInput, request)
        if data["category"] not in self.categories(employee):
            self.deny(self.membership, papers.READS[data["category"]])
        content = data.pop("file").read(uploads.MAX_BYTES + 1)
        papers.add(pk, content=content, **data)
        return self.shown(employee, 201)


@headers
class EmployeeDocumentView(PaperView):
    required = {"GET": EMPLOYEE, "DELETE": EDIT}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.paper(pk)
        extension = uploads.EXTENSIONS[row.file.content_type]
        return sent(row.file, papers.read(row), f"{row.category}{extension}")

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.employee(self.paper(pk).employee_id, EDIT)
        papers.remove(pk)
        return Response(status=204)


# Échéances.


class HrDeadlineSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=deadlines.KINDS)
    object_id = serializers.UUIDField()
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    contract_id = serializers.UUIDField(allow_null=True)
    category = serializers.CharField(help_text="Catégorie de la pièce, ou vide")
    label = serializers.CharField(help_text="Formation, ou vide")
    due_on = serializers.DateField(allow_null=True)
    days = serializers.IntegerField(allow_null=True)


@headers
class DeadlineListView(HrView):
    required = {"GET": VIEW}

    @extend_schema(responses=HrDeadlineSerializer(many=True))
    def get(self, request):
        found = deadlines.listing(self.rights, self.establishment_id)
        return Response(HrDeadlineSerializer(found, many=True).data)
