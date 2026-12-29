"""Campagnes : RLS, clés composées ; textes publiés et retours d'envoi immuables."""

from django.db import migrations

from apps.core.sql import composite, isolation

SENDER, IMAGE, TEMPLATE, VERSION, CAMPAIGN, MESSAGE, EVENT, DEAD = TABLES = [
    f"crm_{name}"
    for name in (
        "mailsender",
        "mailimage",
        "mailtemplate",
        "mailtemplateversion",
        "campaign",
        "message",
        "messageevent",
        "deadcontact",
    )
]
KEYS = [
    (SENDER, "establishment_id", "core_establishment"),
    (IMAGE, "file_id", "core_storedfile"),
    (VERSION, "template_id", TEMPLATE),
    (CAMPAIGN, "establishment_id", "core_establishment"),
    (CAMPAIGN, "segment_id", "crm_segment"),
    (CAMPAIGN, "list_id", "crm_segmentlist"),
    (CAMPAIGN, "template_version_id", VERSION),
    (MESSAGE, "campaign_id", CAMPAIGN),
    (MESSAGE, "customer_id", "socle_customer"),
    (MESSAGE, "consent_id", "crm_consentevent"),
    (EVENT, "message_id", MESSAGE),
    ("crm_preferencelink", "message_id", MESSAGE),
]
FROZEN = """
CREATE FUNCTION crm_campaign_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Cette ligne ne se modifie pas.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER version_frozen BEFORE UPDATE OR DELETE ON crm_mailtemplateversion
    FOR EACH ROW EXECUTE FUNCTION crm_campaign_append_only();
CREATE TRIGGER event_frozen BEFORE UPDATE OR DELETE ON crm_messageevent
    FOR EACH ROW EXECUTE FUNCTION crm_campaign_append_only();

-- RG-CAM-04 : une campagne lancée garde ses mots, son code, son offre et son audience.
CREATE FUNCTION crm_campaign_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.launched_at IS NOT NULL AND (TG_OP = 'DELETE'
        OR (NEW.name, NEW.purpose, NEW.channel, NEW.establishment_id, NEW.segment_id, NEW.list_id,
            NEW.contents, NEW.code, NEW.offer, NEW.offer_conditions, NEW.offer_until,
            NEW.audience, NEW.launched_at)
        IS DISTINCT FROM
        (OLD.name, OLD.purpose, OLD.channel, OLD.establishment_id, OLD.segment_id, OLD.list_id,
            OLD.contents, OLD.code, OLD.offer, OLD.offer_conditions, OLD.offer_until,
            OLD.audience, OLD.launched_at))
    THEN
        RAISE EXCEPTION 'Une campagne lancée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER campaign_frozen BEFORE UPDATE OR DELETE ON crm_campaign
    FOR EACH ROW EXECUTE FUNCTION crm_campaign_frozen();
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0011_campagnes")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(FROZEN),
    ]
