"""RLS et clés composées des recettes (lot V-L10)."""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pos_recipeline", "item_id", "pos_menuitem"),
    ("pos_recipeline", "option_id", "pos_option"),
]


class Migration(migrations.Migration):
    dependencies = [("pos", "0019_recettes")]

    operations = [
        migrations.RunSQL(isolation("pos_recipeline")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
