"""RLS du ménage : traces de propreté, tâches, signalements."""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ("pms_cleanlinessevent", "pms_housekeepingtask", "pms_roomissue")
KEYS = [
    ("pms_cleanlinessevent", "room_id", "pms_room"),
    ("pms_housekeepingtask", "establishment_id", "core_establishment"),
    ("pms_housekeepingtask", "room_id", "pms_room"),
    ("pms_housekeepingtask", "assignee_id", "core_membership"),
    ("pms_roomissue", "room_id", "pms_room"),
    ("pms_roomissue", "block_id", "pms_roomblock"),
]


class Migration(migrations.Migration):
    dependencies = [("pms", "0011_menage")]

    operations = [
        migrations.RunSQL("".join(isolation(table) for table in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
    ]
