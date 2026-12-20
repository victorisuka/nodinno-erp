from rest_framework import serializers

from .models import LegalEntity, Organisation


class OrganisationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organisation
        fields = [
            "id",
            "code",
            "name",
            "status",
            "country",
            "language",
            "timezone",
            "base_currency",
        ]


class LegalEntitySerializer(serializers.ModelSerializer):
    class Meta:
        model = LegalEntity
        fields = [
            "id",
            "legal_name",
            "legal_form",
            "legal_identifiers",
            "head_office_address",
            "accounting_currency",
            "fiscal_year_start_month",
            "fiscal_year_start_day",
            "status",
            "version",
        ]
