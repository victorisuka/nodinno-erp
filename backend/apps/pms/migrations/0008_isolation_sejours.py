"""RLS des séjours ; la chambre d'une réservation ne la retient qu'à partir de `room_from`.

- La contrainte d'exclusion des réservations porte désormais sur [chambre depuis, départ) :
  après un changement de chambre, l'ancienne chambre est libérée pour les nuits restantes.
- L'historique des chambres d'un séjour a sa propre exclusion : une chambre ne porte jamais
  deux séjours la même nuit, y compris dans le passé (RG-SEJ-02).
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ("pms_stay", "pms_stayroom", "pms_occupant")
KEYS = [
    ("pms_stay", "establishment_id", "core_establishment"),
    ("pms_stay", "reservation_id", "pms_reservation"),
    ("pms_stayroom", "stay_id", "pms_stay"),
    ("pms_stayroom", "room_id", "pms_room"),
    ("pms_occupant", "stay_id", "pms_stay"),
    ("pms_occupant", "customer_id", "socle_customer"),
]
EXCLUSIONS = """
ALTER TABLE pms_reservation DROP CONSTRAINT reservation_room_no_overlap;
ALTER TABLE pms_reservation ADD CONSTRAINT reservation_room_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =,
        room_id WITH =,
        daterange(COALESCE(room_from, arrival), departure, '[)') WITH &&
    ) WHERE (room_id IS NOT NULL AND status IN ('option', 'confirmee', 'arrivee'));
ALTER TABLE pms_stayroom ADD CONSTRAINT stay_room_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, room_id WITH =, daterange(start, "end", '[)') WITH &&
    );
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0007_sejours")]

    operations = [
        migrations.RunSQL("".join(isolation(table) for table in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(EXCLUSIONS),
    ]
