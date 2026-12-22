"""Exports vers un tableur : période demandée et réponse HTTP, communs aux modules (0040)."""

import datetime

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers

from .services import spreadsheet

PERIOD = [OpenApiParameter("from", OpenApiTypes.DATE), OpenApiParameter("to", OpenApiTypes.DATE)]
RESPONSES = {(200, spreadsheet.MIME): OpenApiTypes.BINARY}


def period(request, today) -> tuple:
    """`from` et `to`, bornes comprises ; à défaut, du premier du mois à aujourd'hui."""

    def read(key, default):
        text = request.query_params.get(key)
        if not text:
            return default
        try:
            return serializers.DateField().to_internal_value(text)
        except serializers.ValidationError as error:
            raise serializers.ValidationError({key: error.detail}) from error

    end = read("to", today)
    start = read("from", datetime.date(end.year, end.month, 1))
    if start > end:
        raise serializers.ValidationError({"from": ["La période est inversée."]})
    return start, end


def workbook(name, content) -> HttpResponse:
    response = HttpResponse(content, content_type=spreadsheet.MIME)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response
