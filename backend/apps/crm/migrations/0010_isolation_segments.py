"""Segments, passages et listes figées : RLS et clés composées."""

from django.db import migrations

from apps.core.sql import composite, isolation

SEGMENT, MEMBER, LIST, ENTRY = TABLES = [
    f"crm_{name}" for name in ("segment", "segmentmember", "segmentlist", "segmentlistentry")
]
CUSTOMER = "socle_customer"
KEYS = [
    (SEGMENT, "establishment_id", "core_establishment"),
    (MEMBER, "segment_id", SEGMENT),
    (MEMBER, "customer_id", CUSTOMER),
    (LIST, "segment_id", SEGMENT),
    (ENTRY, "list_id", LIST),
    (ENTRY, "customer_id", CUSTOMER),
]


class Migration(migrations.Migration):
    dependencies = [("crm", "0009_segments")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
    ]
