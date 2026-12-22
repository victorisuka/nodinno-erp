"""RLS des réservations ; une chambre ne porte jamais deux réservations actives la même nuit.

Contrainte d'exclusion (RG-PMS-07, RG-DIS-04) : sur une même chambre, les nuits [arrivée,
départ) de deux réservations en option, confirmées ou arrivées ne se chevauchent pas. Un
départ le 12 n'empêche pas une arrivée le 12.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pms_reservation", "establishment_id", "core_establishment"),
    ("pms_reservation", "customer_id", "socle_customer"),
    ("pms_reservation", "room_type_id", "pms_roomtype"),
    ("pms_reservation", "room_id", "pms_room"),
    ("pms_reservation", "plan_id", "pms_rateplan"),
    ("pms_reservation", "source_id", "pms_bookingsource"),
    ("pms_reservation", "agent_id", "socle_customer"),
    ("pms_reservation", "penalty_invoice_id", "socle_invoice"),
    ("pms_reservationnight", "reservation_id", "pms_reservation"),
]
EXCLUSION = """
ALTER TABLE pms_reservation ADD CONSTRAINT reservation_room_no_overlap
    EXCLUDE USING gist (
        organisation_id WITH =, room_id WITH =, daterange(arrival, departure, '[)') WITH &&
    ) WHERE (room_id IS NOT NULL AND status IN ('option', 'confirmee', 'arrivee'));
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0005_reservations")]

    operations = [
        migrations.RunSQL(isolation("pms_reservation") + isolation("pms_reservationnight")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(EXCLUSION),
    ]
