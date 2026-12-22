"""RLS du plan de salle et des commandes (lot V-L2)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "pos_area",
    "pos_table",
    "pos_order",
    "pos_orderline",
    "pos_orderlineoption",
    "pos_orderoperation",
]
KEYS = [
    ("pos_area", "outlet_id", "pos_outlet"),
    ("pos_table", "outlet_id", "pos_outlet"),
    ("pos_table", "area_id", "pos_area"),
    ("pos_order", "establishment_id", "core_establishment"),
    ("pos_order", "outlet_id", "pos_outlet"),
    ("pos_order", "table_id", "pos_table"),
    ("pos_order", "session_id", "socle_cashsession"),
    ("pos_orderline", "order_id", "pos_order"),
    ("pos_orderline", "item_id", "pos_menuitem"),
    ("pos_orderlineoption", "line_id", "pos_orderline"),
    ("pos_orderlineoption", "option_id", "pos_option"),
    ("pos_orderoperation", "order_id", "pos_order"),
]


class Migration(migrations.Migration):
    dependencies = [("pos", "0003_commandes")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
