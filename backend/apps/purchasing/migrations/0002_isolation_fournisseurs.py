"""RLS et clés composées des achats ; deux prix d'un même palier ne se chevauchent pas."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "purchasing_suppliercategory",
    "purchasing_paymentterm",
    "purchasing_supplier",
    "purchasing_suppliercontact",
    "purchasing_supplieraddress",
    "purchasing_supplierestablishment",
    "purchasing_supplierdocument",
    "purchasing_supplierbankaccount",
    "purchasing_supplieritem",
    "purchasing_supplierprice",
]
KEYS = [
    ("purchasing_supplier", "category_id", "purchasing_suppliercategory"),
    ("purchasing_supplier", "payment_term_id", "purchasing_paymentterm"),
    ("purchasing_supplier", "merged_into_id", "purchasing_supplier"),
    ("purchasing_suppliercontact", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplieraddress", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplierestablishment", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplierestablishment", "establishment_id", "core_establishment"),
    ("purchasing_supplierdocument", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplierdocument", "file_id", "core_storedfile"),
    ("purchasing_supplierbankaccount", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplieritem", "supplier_id", "purchasing_supplier"),
    ("purchasing_supplieritem", "stock_item_id", "inventory_stockitem"),
    ("purchasing_supplierprice", "supply_id", "purchasing_supplieritem"),
]
# RG-FOU-04, même par deux saisies simultanées.
NO_OVERLAP = """
CREATE EXTENSION IF NOT EXISTS btree_gist;
ALTER TABLE purchasing_supplierprice ADD CONSTRAINT purchasing_price_no_overlap EXCLUDE USING gist (
    supply_id WITH =,
    (everywhere::int) WITH =,
    (currency::text) WITH =,
    from_quantity WITH =,
    daterange(starts_on, ends_on, '[]') WITH &&
);
"""


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0001_fournisseurs")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(NO_OVERLAP),
    ]
