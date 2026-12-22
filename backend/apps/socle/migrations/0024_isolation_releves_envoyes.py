"""RLS des relevés envoyés."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("socle_statementsending", "establishment_id", "core_establishment"),
    ("socle_statementsending", "customer_id", "socle_customer"),
    ("socle_statementsending", "document_id", "core_storedfile"),
]


class Migration(migrations.Migration):
    dependencies = [("socle", "0023_releves_envoyes")]

    operations = [
        migrations.RunSQL(isolation("socle_statementsending")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
