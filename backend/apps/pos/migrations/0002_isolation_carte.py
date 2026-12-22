"""RLS des points de vente, des terminaux et de la carte (lot V-L1)."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "pos_station",
    "pos_outlet",
    "pos_outletregister",
    "pos_terminal",
    "pos_category",
    "pos_optiongroup",
    "pos_option",
    "pos_menuitem",
    "pos_menuitemoutlet",
    "pos_menuitemoptiongroup",
]
KEYS = [
    ("pos_station", "establishment_id", "core_establishment"),
    ("pos_outlet", "establishment_id", "core_establishment"),
    ("pos_outletregister", "outlet_id", "pos_outlet"),
    ("pos_outletregister", "register_id", "socle_cashregister"),
    ("pos_terminal", "establishment_id", "core_establishment"),
    ("pos_terminal", "outlet_id", "pos_outlet"),
    ("pos_terminal", "register_id", "socle_cashregister"),
    ("pos_category", "establishment_id", "core_establishment"),
    ("pos_category", "station_id", "pos_station"),
    ("pos_optiongroup", "establishment_id", "core_establishment"),
    ("pos_option", "group_id", "pos_optiongroup"),
    ("pos_menuitem", "establishment_id", "core_establishment"),
    ("pos_menuitem", "category_id", "pos_category"),
    ("pos_menuitem", "station_id", "pos_station"),
    ("pos_menuitem", "photo_id", "core_storedfile"),
    ("pos_menuitemoutlet", "item_id", "pos_menuitem"),
    ("pos_menuitemoutlet", "outlet_id", "pos_outlet"),
    ("pos_menuitemoptiongroup", "item_id", "pos_menuitem"),
    ("pos_menuitemoptiongroup", "group_id", "pos_optiongroup"),
]


class Migration(migrations.Migration):
    dependencies = [("pos", "0001_carte")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
