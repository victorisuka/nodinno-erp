"""Maintenance : RLS, clés composées, ordre clôturé ou annulé figé, relevés immuables."""

from django.db import migrations

from apps.core.sql import composite, isolation

PLACE, FILE = "core_establishment", "core_storedfile"
LOCATION, FAMILY, TEAM, MEMBER, EQUIPMENT, MOVE, READING, ORDER, TASK, TIME, REQUEST, FOLLOWER, PHOTO = (
    f"maintenance_{name}"
    for name in (
        "location",
        "family",
        "team",
        "teammember",
        "equipment",
        "equipmentmove",
        "meterreading",
        "workorder",
        "workordertask",
        "worktime",
        "request",
        "requestfollower",
        "photo",
    )
)
TABLES = [
    LOCATION, FAMILY, TEAM, MEMBER, EQUIPMENT, MOVE, READING, ORDER, TASK, TIME, REQUEST, FOLLOWER,
    PHOTO,
]
KEYS = [
    (LOCATION, "establishment_id", PLACE),
    (LOCATION, "parent_id", LOCATION),
    (FAMILY, "establishment_id", PLACE),
    (TEAM, "establishment_id", PLACE),
    (MEMBER, "team_id", TEAM),
    (EQUIPMENT, "establishment_id", PLACE),
    (EQUIPMENT, "family_id", FAMILY),
    (EQUIPMENT, "location_id", LOCATION),
    (EQUIPMENT, "parent_id", EQUIPMENT),
    (EQUIPMENT, "photo_id", FILE),
    (EQUIPMENT, "manual_id", FILE),
    (MOVE, "equipment_id", EQUIPMENT),
    (MOVE, "from_location_id", LOCATION),
    (MOVE, "to_location_id", LOCATION),
    (READING, "equipment_id", EQUIPMENT),
    (ORDER, "establishment_id", PLACE),
    (ORDER, "location_id", LOCATION),
    (ORDER, "equipment_id", EQUIPMENT),
    (ORDER, "team_id", TEAM),
    (ORDER, "previous_id", ORDER),
    (TASK, "order_id", ORDER),
    (TIME, "order_id", ORDER),
    (REQUEST, "establishment_id", PLACE),
    (REQUEST, "location_id", LOCATION),
    (REQUEST, "equipment_id", EQUIPMENT),
    (REQUEST, "family_id", FAMILY),
    (REQUEST, "work_order_id", ORDER),
    (REQUEST, "previous_order_id", ORDER),
    (FOLLOWER, "request_id", REQUEST),
    (PHOTO, "request_id", REQUEST),
    (PHOTO, "order_id", ORDER),
    (PHOTO, "file_id", FILE),
]
RULES = f"""
CREATE FUNCTION maintenance_order_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status IN ('cloture', 'annule') THEN
        RAISE EXCEPTION 'Un ordre clôturé ou annulé ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER order_frozen BEFORE UPDATE OR DELETE ON {ORDER}
    FOR EACH ROW EXECUTE FUNCTION maintenance_order_frozen();

CREATE FUNCTION maintenance_order_part_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN target := OLD.order_id; ELSE target := NEW.order_id; END IF;
    IF (SELECT status FROM {ORDER} WHERE id = target) IN ('cloture', 'annule') THEN
        RAISE EXCEPTION 'Un ordre clôturé ou annulé ne se modifie pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
""" + "".join(
    f"""
CREATE TRIGGER order_part_frozen BEFORE INSERT OR UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION maintenance_order_part_frozen();
"""
    for table in (TASK, TIME, PHOTO)
) + f"""
CREATE FUNCTION maintenance_reading_frozen() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Un relevé de compteur ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reading_frozen BEFORE UPDATE OR DELETE ON {READING}
    FOR EACH ROW EXECUTE FUNCTION maintenance_reading_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("maintenance", "0001_lieux_equipements_ordres"),
        ("core", "0024_livres_fermes"),
    ]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(RULES),
    ]
