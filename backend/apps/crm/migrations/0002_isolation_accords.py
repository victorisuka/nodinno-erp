"""Accords : RLS, clés composées, journal immuable, textes publiés figés.

Le client qui ouvre son lien n'est membre d'aucune organisation : la base ne lui montre que la ligne
dont il présente le jeton exact.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

HOUSE, ENTITY, CUSTOMER, FILE = (
    "core_establishment",
    "core_legalentity",
    "socle_customer",
    "core_storedfile",
)
TEXT, SENDER, PAPER, EVENT, SUPPRESSION, LINK, PASS = TABLES = [
    f"crm_{name}"
    for name in (
        "consenttext", "textsender", "consentpaper", "consentevent", "suppression",
        "preferencelink", "consentpass",
    )
]
KEYS = [
    (SENDER, "text_id", TEXT),
    (SENDER, "legal_entity_id", ENTITY),
    (PAPER, "customer_id", CUSTOMER),
    (PAPER, "file_id", FILE),
    (EVENT, "customer_id", CUSTOMER),
    (EVENT, "legal_entity_id", ENTITY),
    (EVENT, "text_id", TEXT),
    (EVENT, "establishment_id", HOUSE),
    (EVENT, "paper_id", PAPER),
    (SUPPRESSION, "legal_entity_id", ENTITY),
    (SUPPRESSION, "lifted_by_id", EVENT),
    (LINK, "customer_id", CUSTOMER),
    (LINK, "establishment_id", HOUSE),
    (PASS, "customer_id", CUSTOMER),
]
FROZEN = """
CREATE POLICY token_select ON crm_preferencelink FOR SELECT
    USING (token_hash = NULLIF(current_setting('app.lookup_token', true), ''));

-- RG-ACC-01 : une décision s'ajoute, elle ne se réécrit pas. La fiche signée non plus.
CREATE FUNCTION crm_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Le journal des accords ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER event_frozen BEFORE UPDATE OR DELETE ON crm_consentevent
    FOR EACH ROW EXECUTE FUNCTION crm_append_only();
CREATE TRIGGER paper_frozen BEFORE UPDATE OR DELETE ON crm_consentpaper
    FOR EACH ROW EXECUTE FUNCTION crm_append_only();

-- Une opposition se lève une fois ; elle ne s'efface pas et ne change pas de contact.
CREATE FUNCTION crm_suppression_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' OR OLD.lifted_at IS NOT NULL
        OR (NEW.contact_hash, NEW.channel, NEW.purpose, NEW.legal_entity_id, NEW.reason)
        IS DISTINCT FROM
        (OLD.contact_hash, OLD.channel, OLD.purpose, OLD.legal_entity_id, OLD.reason)
    THEN
        RAISE EXCEPTION 'Une opposition ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER suppression_frozen BEFORE UPDATE OR DELETE ON crm_suppression
    FOR EACH ROW EXECUTE FUNCTION crm_suppression_frozen();

-- RG-ACC-06 : un texte publié garde ses mots et ses sociétés ; il peut seulement être retiré.
CREATE FUNCTION crm_text_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.published_at IS NOT NULL AND (TG_OP = 'DELETE' OR OLD.withdrawn_at IS NOT NULL
        OR (NEW.purpose, NEW.language, NEW.body, NEW.version, NEW.published_at)
        IS DISTINCT FROM
        (OLD.purpose, OLD.language, OLD.body, OLD.version, OLD.published_at))
    THEN
        RAISE EXCEPTION 'Un texte publié ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER text_frozen BEFORE UPDATE OR DELETE ON crm_consenttext
    FOR EACH ROW EXECUTE FUNCTION crm_text_frozen();

CREATE FUNCTION crm_sender_frozen() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM crm_consenttext t
        WHERE t.id = COALESCE(NEW.text_id, OLD.text_id) AND t.published_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'Un texte publié garde ses sociétés.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sender_frozen BEFORE INSERT OR UPDATE OR DELETE ON crm_textsender
    FOR EACH ROW EXECUTE FUNCTION crm_sender_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0001_accords")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]
