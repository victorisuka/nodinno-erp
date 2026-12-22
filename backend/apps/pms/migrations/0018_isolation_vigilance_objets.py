"""RLS de la vigilance, des objets trouvés et du pré-enregistrement.

Le client qui ouvre son lien n'est membre d'aucune organisation : comme pour une invitation,
la base ne lui montre que la ligne dont il présente le jeton exact.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ("pms_watchentry", "pms_watchdecision", "pms_lostitem", "pms_preregistration")
KEYS = [
    ("pms_watchentry", "customer_id", "socle_customer"),
    ("pms_watchdecision", "reservation_id", "pms_reservation"),
    ("pms_lostitem", "establishment_id", "core_establishment"),
    ("pms_lostitem", "room_id", "pms_room"),
    ("pms_lostitem", "reservation_id", "pms_reservation"),
    ("pms_preregistration", "reservation_id", "pms_reservation"),
]
TOKEN = """
CREATE POLICY token_select ON pms_preregistration FOR SELECT
    USING (token_hash = NULLIF(current_setting('app.lookup_token', true), ''));
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0017_vigilance_objets")]

    operations = [
        migrations.RunSQL("".join(isolation(table) for table in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(TOKEN),
    ]
