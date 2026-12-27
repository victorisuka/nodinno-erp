"""Linge : RLS, clés composées, mouvements immuables, inventaires et sorties figés une fois clos."""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE = "core_establishment"
TYPE, ALLOTMENT, PLACE, BALANCE, MOVEMENT, DISCARD, COUNT, LINE = TABLES = [
    f"laundry_{name}"
    for name in (
        "linentype", "allotment", "place", "balance", "movement", "discard", "count", "countline",
    )
]
KEYS = [
    (TYPE, "establishment_id", HOUSE),
    (ALLOTMENT, "linen_type_id", TYPE),
    (PLACE, "establishment_id", HOUSE),
    (BALANCE, "linen_type_id", TYPE),
    (BALANCE, "place_id", PLACE),
    (MOVEMENT, "establishment_id", HOUSE),
    (MOVEMENT, "linen_type_id", TYPE),
    (MOVEMENT, "from_place_id", PLACE),
    (MOVEMENT, "to_place_id", PLACE),
    (MOVEMENT, "reverses_id", MOVEMENT),
    (DISCARD, "establishment_id", HOUSE),
    (DISCARD, "linen_type_id", TYPE),
    (DISCARD, "place_id", PLACE),
    (DISCARD, "movement_id", MOVEMENT),
    (COUNT, "establishment_id", HOUSE),
    (COUNT, "place_id", PLACE),
    (LINE, "count_id", COUNT),
    (LINE, "linen_type_id", TYPE),
]
FROZEN = """
-- RG-LIN-02 : un mouvement s'annule par son inverse.
CREATE FUNCTION laundry_movement_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un mouvement de linge ne se modifie pas : il s''annule.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER movement_frozen BEFORE UPDATE OR DELETE ON laundry_movement
    FOR EACH ROW EXECUTE FUNCTION laundry_movement_frozen();

CREATE FUNCTION laundry_decided_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.status NOT IN ('a_approuver', 'ouvert', 'a_valider') THEN
        RAISE EXCEPTION 'Une sortie décidée ou un inventaire clos ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER discard_frozen BEFORE UPDATE OR DELETE ON laundry_discard
    FOR EACH ROW EXECUTE FUNCTION laundry_decided_frozen();
CREATE TRIGGER count_frozen BEFORE UPDATE OR DELETE ON laundry_count
    FOR EACH ROW EXECUTE FUNCTION laundry_decided_frozen();

CREATE FUNCTION laundry_countline_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR EXISTS (
        SELECT 1 FROM laundry_count c
        WHERE c.id = NEW.count_id AND c.status NOT IN ('ouvert', 'a_valider')
    ) THEN
        RAISE EXCEPTION 'Un inventaire clos ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER countline_frozen BEFORE INSERT OR UPDATE OR DELETE ON laundry_countline
    FOR EACH ROW EXECUTE FUNCTION laundry_countline_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("laundry", "0001_linge")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]
