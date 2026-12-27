"""Inventaires du linge : /api/v1/laundry/counts (6.4)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.services import money

from .models import Count, State
from .services import common, counts
from .views import COUNT, PIECES, VIEW, LaundryView, LinenReasonInput, headers, names, valid


class LinenCountRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Count.Status.choices)
    place = serializers.CharField()
    state = serializers.ChoiceField(choices=State.choices)
    opened_at = serializers.DateTimeField()
    opened_by = serializers.CharField(allow_null=True)
    submitted_at = serializers.DateTimeField(allow_null=True)
    submitted_by = serializers.CharField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.CharField(allow_null=True)
    reason = serializers.CharField()
    version = serializers.IntegerField()


class LinenCountLineSerializer(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    linen = serializers.CharField()
    counted = serializers.IntegerField(allow_null=True)
    counted_by = serializers.CharField(allow_null=True)
    note = serializers.CharField()
    # Vides pendant le comptage : on compte sans savoir ce qui est attendu.
    expected = serializers.IntegerField(allow_null=True)
    gap = serializers.IntegerField(allow_null=True)
    needs_reason = serializers.BooleanField(help_text="Écart au-dessus du seuil, sans motif")
    value = serializers.CharField(allow_null=True, help_text="Écart au coût de remplacement")


class LinenCountSerializer(LinenCountRowSerializer):
    lines = LinenCountLineSerializer(many=True)
    currency = serializers.CharField()
    took_part = serializers.BooleanField(help_text="La personne qui lit a compté")


class LinenCountInput(serializers.Serializer):
    place_id = serializers.UUIDField()


class LinenCountLineInput(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    # Vide : pas compté. Zéro : il n'y en a plus. Absent : inchangé.
    counted = serializers.IntegerField(
        allow_null=True, required=False, min_value=0, max_value=PIECES
    )
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class LinenCountLinesInput(serializers.Serializer):
    lines = LinenCountLineInput(many=True, max_length=200)


class LinenCountVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


def _people(count) -> list:
    return [count.opened_by_id, count.submitted_by_id, count.closed_by_id]


def _row(count, people) -> dict:
    return {
        "id": count.pk,
        "number": count.number,
        "status": count.status,
        "place": count.place.name,
        "state": count.place.state,
        "opened_at": count.opened_at,
        "opened_by": people.get(count.opened_by_id),
        "submitted_at": count.submitted_at,
        "submitted_by": people.get(count.submitted_by_id),
        "closed_at": count.closed_at,
        "closed_by": people.get(count.closed_by_id),
        "reason": count.reason,
        "version": count.version,
    }


class CountView(LaundryView):
    def sheet(self, pk, status=200):
        count = Count.objects.select_related("place").get(pk=pk)
        lines = list(count.lines.select_related("linen_type"))
        people = names([*_people(count), *(line.counted_by_id for line in lines)])
        blind, currency = count.status == Count.Status.OPEN, self.currency()
        limit = common.threshold(self.establishment_id)
        shown = []
        for line in sorted(lines, key=lambda row: str(row.linen_type).lower()):
            gap = None if blind or line.counted is None else line.counted - line.expected
            cost = line.linen_type.replacement_cost
            shown.append(
                {
                    "linen_type_id": line.linen_type_id,
                    "linen": str(line.linen_type),
                    "counted": line.counted,
                    "counted_by": people.get(line.counted_by_id),
                    "note": line.note,
                    "expected": None if blind else line.expected,
                    "gap": gap,
                    "needs_reason": gap is not None and abs(gap) > limit and not line.note,
                    "value": None
                    if gap is None or cost is None
                    else str(money.quantize(gap * cost, currency)),
                }
            )
        data = {
            **_row(count, people),
            "lines": shown,
            "currency": currency,
            "took_part": self.request.user.pk in counts.counted_by(count),
        }
        return Response(LinenCountSerializer(data).data, status=status)

    def act(self, pk, perform, **values):
        self.here(Count, pk)
        perform(pk, **values)
        return self.sheet(pk)


@headers
class CountListView(CountView):
    required = {"GET": VIEW, "POST": COUNT}

    @extend_schema(
        parameters=[OpenApiParameter("page", int)], responses=LinenCountRowSerializer(many=True)
    )
    def get(self, request):
        rows = Count.objects.filter(establishment_id=self.establishment_id)

        def show(page):
            people = names(pk for row in page for pk in _people(row))
            return LinenCountRowSerializer([_row(row, people) for row in page], many=True).data

        return self.paged(request, rows.select_related("place").order_by("-number"), show)

    @extend_schema(request=LinenCountInput, responses={201: LinenCountSerializer})
    def post(self, request):
        count = counts.open_count(self.establishment_id, **valid(LinenCountInput, request))
        return self.sheet(count.pk, 201)


@headers
class CountDetailView(CountView):
    required = {"GET": VIEW}

    @extend_schema(responses=LinenCountSerializer)
    def get(self, request, pk):
        self.here(Count, pk)
        return self.sheet(pk)


@headers
class CountLinesView(CountView):
    required = {"PUT": COUNT}

    @extend_schema(request=LinenCountLinesInput, responses=LinenCountSerializer)
    def put(self, request, pk):
        self.here(Count, pk)
        return self.act(pk, counts.save_lines, **valid(LinenCountLinesInput, request))


@headers
class CountSubmitView(CountView):
    required = {"POST": COUNT}

    @extend_schema(request=None, responses=LinenCountSerializer)
    def post(self, request, pk):
        return self.act(pk, counts.submit)


class CountDecisionView(CountView):
    required = {"POST": counts.APPROVE}
    perform = None

    @extend_schema(request=LinenCountVersionInput, responses=LinenCountSerializer)
    def post(self, request, pk):
        self.here(Count, pk)
        version = valid(LinenCountVersionInput, request)["version"]
        return self.act(pk, type(self).perform, expected_version=version)


@headers
class CountApproveView(CountDecisionView):
    perform = counts.approve


@headers
class CountReopenView(CountDecisionView):
    perform = counts.reopen


@headers
class CountCancelView(CountView):
    required = {"POST": counts.APPROVE}

    @extend_schema(request=LinenReasonInput, responses=LinenCountSerializer)
    def post(self, request, pk):
        self.here(Count, pk)
        return self.act(pk, counts.cancel, **valid(LinenReasonInput, request))
