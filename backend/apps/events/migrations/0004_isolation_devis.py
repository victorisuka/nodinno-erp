"""Devis : RLS, clés composées, et versions envoyées figées par la base (RG-DVS-01)."""

from django.db import migrations

from apps.core.sql import composite, isolation

PLACE, FILE, BOOKING = "core_establishment", "core_storedfile", "events_booking"
SERVICE, PACKAGE, ENTRY, TERMS, QUOTE, LINE, SENDING = TABLES = [
    f"events_{name}"
    for name in (
        "service",
        "package",
        "packageline",
        "terms",
        "quote",
        "quoteline",
        "quotesending",
    )
]
KEYS = [
    (SERVICE, "establishment_id", PLACE),
    (PACKAGE, "establishment_id", PLACE),
    (ENTRY, "package_id", PACKAGE),
    (ENTRY, "service_id", SERVICE),
    (TERMS, "establishment_id", PLACE),
    (QUOTE, "booking_id", BOOKING),
    (QUOTE, "terms_id", TERMS),
    (QUOTE, "document_id", FILE),
    (QUOTE, "agreement_id", FILE),
    (QUOTE, "contract_id", FILE),
    (LINE, "quote_id", QUOTE),
    (LINE, "service_id", SERVICE),
    (SENDING, "quote_id", QUOTE),
]
# Ce que le client a reçu. Son identité et les fichiers peuvent seulement s'effacer
# (anonymisation) ; un fichier ne se remplace pas.
FROZEN = (
    "booking_id",
    "number",
    "currency",
    "guests",
    "valid_until",
    "terms_id",
    "terms_copy",
    "facts",
    "total_ht",
    "total_tax",
    "total",
    "total_discount",
    "total_lodging",
    "taxes",
    "sent_at",
)
KEPT = ("document_id", "agreement_id", "contract_id")
SAME = " OR ".join(
    [
        *(f"NEW.{name} IS DISTINCT FROM OLD.{name}" for name in FROZEN),
        *(
            f"(OLD.{name} IS NOT NULL AND NEW.{name} IS NOT NULL AND NEW.{name} <> OLD.{name})"
            for name in KEPT
        ),
        "(NEW.note <> OLD.note AND NEW.note <> '')",
        "(OLD.accepted_at IS NOT NULL AND (NEW.accepted_at IS DISTINCT FROM OLD.accepted_at"
        " OR NEW.document_sha256 <> OLD.document_sha256))",
        "NEW.status IN ('brouillon', 'en_accord')",
    ]
)
RULES = f"""
CREATE FUNCTION events_quote_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status IN ('brouillon', 'en_accord') THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Un devis envoyé ne se supprime pas.' USING ERRCODE = 'check_violation';
    END IF;
    IF {SAME} THEN
        RAISE EXCEPTION 'Un devis envoyé ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER quote_frozen BEFORE UPDATE OR DELETE ON {QUOTE}
    FOR EACH ROW EXECUTE FUNCTION events_quote_frozen();

CREATE FUNCTION events_quote_line_frozen() RETURNS trigger AS $$
DECLARE
    target uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN target := NEW.quote_id; ELSE target := OLD.quote_id; END IF;
    IF TG_OP = 'UPDATE' AND NEW.quote_id <> OLD.quote_id
        OR (SELECT status FROM {QUOTE} WHERE id = target) <> 'brouillon' THEN
        RAISE EXCEPTION 'Les lignes d''un devis envoyé ne se modifient pas.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER quote_line_frozen BEFORE INSERT OR UPDATE OR DELETE ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION events_quote_line_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("events", "0003_devis")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]
