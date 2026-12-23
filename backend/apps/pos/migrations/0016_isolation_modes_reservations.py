"""RLS et clés composées des réservations de tables et de leurs rappels (V-L8)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["pos_tablereservation", "pos_tablereminder"]
KEYS = [
    ("pos_tablereservation", "establishment_id", "core_establishment"),
    ("pos_tablereservation", "outlet_id", "pos_outlet"),
    ("pos_tablereservation", "table_id", "pos_table"),
    ("pos_tablereservation", "customer_id", "socle_customer"),
    ("pos_tablereservation", "order_id", "pos_order"),
    ("pos_tablereminder", "reservation_id", "pos_tablereservation"),
    ("pos_outlet", "tray_item_id", "pos_menuitem"),
]


class Migration(migrations.Migration):
    dependencies = [("pos", "0015_modes_reservations")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
