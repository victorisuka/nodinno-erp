"""RLS des tables clients et clés étrangères composées (spécifications CORE, 4.2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "socle_customercounter",
    "socle_customer",
    "socle_customercontact",
    "socle_customeraddress",
    "socle_customeridentitydocument",
]
KEYS = [
    ("socle_customer", "company_id", "socle_customer"),
    ("socle_customer", "merged_into_id", "socle_customer"),
    ("socle_customer", "walk_in_establishment_id", "core_establishment"),
    ("socle_customercontact", "customer_id", "socle_customer"),
    ("socle_customeraddress", "customer_id", "socle_customer"),
    ("socle_customeridentitydocument", "customer_id", "socle_customer"),
]


class Migration(migrations.Migration):
    dependencies = [("socle", "0001_clients"), ("core", "0014_isolation_sessions")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
