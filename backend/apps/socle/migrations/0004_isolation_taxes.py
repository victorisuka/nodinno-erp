"""RLS des devises et taxes, clés composées et taux sans chevauchement (RG-TAX-01)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "socle_currency",
    "socle_exchangerate",
    "socle_salesfamily",
    "socle_tax",
    "socle_taxestablishment",
    "socle_taxrate",
    "socle_taxexemption",
]
KEYS = [
    ("socle_taxestablishment", "tax_id", "socle_tax"),
    ("socle_taxestablishment", "establishment_id", "core_establishment"),
    ("socle_taxrate", "tax_id", "socle_tax"),
    ("socle_taxexemption", "tax_id", "socle_tax"),
    ("socle_taxexemption", "customer_id", "socle_customer"),
]
# Deux périodes d'une même taxe ne se chevauchent jamais, même par deux saisies simultanées.
NO_OVERLAP = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE socle_taxrate ADD CONSTRAINT tax_rate_no_overlap EXCLUDE USING gist (
    tax_id WITH =,
    daterange(valid_from, valid_to, '[)') WITH &&
);
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0003_devises_taxes")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(NO_OVERLAP),
    ]
