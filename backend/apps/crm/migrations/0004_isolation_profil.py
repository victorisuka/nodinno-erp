"""Profil, faits et mesures : RLS et clés composées."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE, CUSTOMER = "core_establishment", "socle_customer"
PROFILE, FACT, METRIC = TABLES = [
    f"crm_{name}" for name in ("customerprofile", "customerfact", "customermetric")
]
KEYS = [
    (PROFILE, "customer_id", CUSTOMER),
    (FACT, "profile_id", PROFILE),
    (FACT, "establishment_id", HOUSE),
    (FACT, "payer_id", CUSTOMER),
    (METRIC, "profile_id", PROFILE),
    (METRIC, "establishment_id", HOUSE),
]


class Migration(migrations.Migration):
    dependencies = [("crm", "0003_profil_historique")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
    ]
