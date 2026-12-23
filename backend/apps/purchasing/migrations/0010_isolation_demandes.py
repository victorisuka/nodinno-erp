"""RLS et clés composées des demandes d'achat."""

from django.db import migrations

from apps.core.sql import composite, isolation

REQUEST, LINE = "purchasing_purchaserequest", "purchasing_purchaserequestline"
LINK, FILE = "purchasing_purchaserequestlink", "purchasing_purchaserequestfile"
DEPARTMENT, WAREHOUSE = "purchasing_department", "inventory_warehouse"
TABLES = [REQUEST, LINE, LINK, FILE]
KEYS = [
    (DEPARTMENT, "warehouse_id", WAREHOUSE),
    (REQUEST, "establishment_id", "core_establishment"),
    (REQUEST, "department_id", DEPARTMENT),
    (REQUEST, "warehouse_id", WAREHOUSE),
    (LINE, "request_id", REQUEST),
    (LINE, "stock_item_id", "inventory_stockitem"),
    (LINK, "request_line_id", LINE),
    (LINK, "order_id", "purchasing_purchaseorder"),
    (FILE, "request_id", REQUEST),
    (FILE, "file_id", "core_storedfile"),
]


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0009_demandes")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
