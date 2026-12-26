"""Fiches d'exécution : RLS, clés composées, et versions diffusées figées par la base."""

from django.db import migrations

from apps.core.sql import composite, isolation

BOOKING, SHEET, ITEM = "events_booking", "events_sheet", "events_sheetitem"
MEMBER, ACK, DONE = "events_teammember", "events_sheetack", "events_stepdone"
TABLES = [MEMBER, SHEET, ITEM, ACK, DONE]
KEYS = [
    (MEMBER, "establishment_id", "core_establishment"),
    (SHEET, "booking_id", BOOKING),
    (ITEM, "sheet_id", SHEET),
    (ACK, "sheet_id", SHEET),
    (DONE, "booking_id", BOOKING),
]
FROZEN = ("booking_id", "number", "facts", "teams", "published_at", "published_by_id")
KEPT = ("organisation_id", "sheet_id", "position", "key", "kind", "team", "starts_at", "guests")


def changed(names):
    return " OR ".join(f"NEW.{name} IS DISTINCT FROM OLD.{name}" for name in names)


# Une ligne diffusée ne peut que perdre son texte : délai des allergies, client anonymisé.
RULES = f"""
CREATE FUNCTION events_sheet_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'brouillon' THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Une fiche diffusée ne se supprime pas.' USING ERRCODE = 'check_violation';
    END IF;
    IF {changed(FROZEN)} OR NEW.status = 'brouillon'
        OR (OLD.status = 'remplacee' AND NEW.status <> 'remplacee') THEN
        RAISE EXCEPTION 'Une fiche diffusée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sheet_frozen BEFORE UPDATE OR DELETE ON {SHEET}
    FOR EACH ROW EXECUTE FUNCTION events_sheet_frozen();

CREATE FUNCTION events_sheet_item_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.sheet_id; ELSE target := OLD.sheet_id; END IF;
    IF (SELECT status FROM {SHEET} WHERE id = target) = 'brouillon' THEN
        IF TG_OP = 'UPDATE' AND NEW.sheet_id <> OLD.sheet_id THEN
            RAISE EXCEPTION 'Une ligne reste sur sa fiche.' USING ERRCODE = 'check_violation';
        END IF;
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP <> 'UPDATE' OR NEW.label <> '' OR {changed(KEPT)} THEN
        RAISE EXCEPTION 'Une fiche diffusée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sheet_item_frozen BEFORE INSERT OR UPDATE OR DELETE ON {ITEM}
    FOR EACH ROW EXECUTE FUNCTION events_sheet_item_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("events", "0007_fiche_execution")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]
