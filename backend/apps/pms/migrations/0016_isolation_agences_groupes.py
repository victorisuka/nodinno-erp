"""RLS des agences, commissions, groupes et liste d'attente.

RG-AGE-03 : une commission payée ne se modifie ni ne se supprime ; une correction crée un
ajustement.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = (
    "pms_reservationgroup",
    "pms_agency",
    "pms_agencyrate",
    "pms_commission",
    "pms_waitlistentry",
)
KEYS = [
    ("pms_reservation", "group_id", "pms_reservationgroup"),
    ("pms_reservationgroup", "establishment_id", "core_establishment"),
    ("pms_reservationgroup", "leader_id", "socle_customer"),
    ("pms_agency", "customer_id", "socle_customer"),
    ("pms_agencyrate", "agency_id", "pms_agency"),
    ("pms_agencyrate", "plan_id", "pms_rateplan"),
    ("pms_agencyrate", "room_type_id", "pms_roomtype"),
    ("pms_commission", "agency_id", "pms_agency"),
    ("pms_commission", "reservation_id", "pms_reservation"),
    ("pms_waitlistentry", "establishment_id", "core_establishment"),
    ("pms_waitlistentry", "customer_id", "socle_customer"),
    ("pms_waitlistentry", "room_type_id", "pms_roomtype"),
    ("pms_waitlistentry", "reservation_id", "pms_reservation"),
]
FROZEN = """
CREATE FUNCTION pms_commission_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'payee' THEN
        RAISE EXCEPTION 'Une commission payée est figée : corrigez-la par un ajustement.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER commission_frozen BEFORE UPDATE OR DELETE ON pms_commission
    FOR EACH ROW EXECUTE FUNCTION pms_commission_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0015_agences_groupes")]

    operations = [
        migrations.RunSQL("".join(isolation(table) for table in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FROZEN),
    ]
