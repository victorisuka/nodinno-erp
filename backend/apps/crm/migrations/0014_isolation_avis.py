"""Questionnaires et avis : RLS, clés composées ; ce qu'un client a écrit ne se modifie pas."""

from django.db import migrations

from apps.core.sql import composite, isolation

SURVEY, INVITATION, RESPONSE, REVIEW = TABLES = [
    f"crm_{name}" for name in ("survey", "surveyinvitation", "surveyresponse", "review")
]
CUSTOMER, COMPLAINT = "socle_customer", "crm_complaint"
KEYS = [
    (SURVEY, "establishment_id", "core_establishment"),
    ("crm_campaign", "survey_id", SURVEY),
    (INVITATION, "survey_id", SURVEY),
    (INVITATION, "message_id", "crm_message"),
    (INVITATION, "customer_id", CUSTOMER),
    (RESPONSE, "survey_id", SURVEY),
    (RESPONSE, "invitation_id", INVITATION),
    (RESPONSE, "customer_id", CUSTOMER),
    (RESPONSE, "complaint_id", COMPLAINT),
    (REVIEW, "establishment_id", "core_establishment"),
    (REVIEW, "customer_id", CUSTOMER),
    (REVIEW, "complaint_id", COMPLAINT),
]
RULES = """
-- La page publique ne connaît que son jeton.
CREATE POLICY token_select ON crm_survey FOR SELECT
    USING (token_hash = NULLIF(current_setting('app.lookup_token', true), ''));
CREATE POLICY token_select ON crm_surveyinvitation FOR SELECT
    USING (token_hash = NULLIF(current_setting('app.lookup_token', true), ''));

-- Des notes comparables : un questionnaire qui a servi garde ses questions.
CREATE FUNCTION crm_survey_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.status <> 'brouillon' AND (TG_OP = 'DELETE'
        OR (NEW.establishment_id, NEW.variant, NEW.themes, NEW.token_hash) IS DISTINCT FROM
           (OLD.establishment_id, OLD.variant, OLD.themes, OLD.token_hash))
    THEN
        RAISE EXCEPTION 'Ce questionnaire a servi : il ne change plus.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER survey_frozen BEFORE UPDATE OR DELETE ON crm_survey
    FOR EACH ROW EXECUTE FUNCTION crm_survey_frozen();

-- RG-AVI-01. Un texte peut seulement s'effacer, à l'anonymisation.
CREATE FUNCTION crm_response_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
        OR (NEW.survey_id, NEW.invitation_id, NEW.score, NEW.first, NEW.second, NEW.third,
            NEW.language, NEW.created_at) IS DISTINCT FROM
           (OLD.survey_id, OLD.invitation_id, OLD.score, OLD.first, OLD.second, OLD.third,
            OLD.language, OLD.created_at)
        OR NEW.comment NOT IN (OLD.comment, '') OR NEW.signature NOT IN (OLD.signature, '')
    THEN
        RAISE EXCEPTION 'Un avis reçu ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER response_frozen BEFORE UPDATE OR DELETE ON crm_surveyresponse
    FOR EACH ROW EXECUTE FUNCTION crm_response_frozen();

CREATE FUNCTION crm_review_frozen() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE'
        OR (NEW.establishment_id, NEW.platform, NEW.published_on, NEW.rating, NEW.scale,
            NEW.url, NEW.digest) IS DISTINCT FROM
           (OLD.establishment_id, OLD.platform, OLD.published_on, OLD.rating, OLD.scale,
            OLD.url, OLD.digest)
        OR NEW.body NOT IN (OLD.body, '') OR NEW.author NOT IN (OLD.author, '')
    THEN
        RAISE EXCEPTION 'Un avis reçu ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER review_frozen BEFORE UPDATE OR DELETE ON crm_review
    FOR EACH ROW EXECUTE FUNCTION crm_review_frozen();

-- Un message automatique lancé garde aussi son déclencheur, son questionnaire et sa limite.
CREATE OR REPLACE FUNCTION crm_campaign_frozen() RETURNS trigger AS $$
BEGIN
    IF OLD.launched_at IS NOT NULL AND (TG_OP = 'DELETE'
        OR (NEW.name, NEW.purpose, NEW.channel, NEW.establishment_id, NEW.segment_id, NEW.list_id,
            NEW.contents, NEW.code, NEW.offer, NEW.offer_conditions, NEW.offer_until,
            NEW.audience, NEW.launched_at, NEW.trigger, NEW.survey_id, NEW.repeat_days)
        IS DISTINCT FROM
        (OLD.name, OLD.purpose, OLD.channel, OLD.establishment_id, OLD.segment_id, OLD.list_id,
            OLD.contents, OLD.code, OLD.offer, OLD.offer_conditions, OLD.offer_until,
            OLD.audience, OLD.launched_at, OLD.trigger, OLD.survey_id, OLD.repeat_days))
    THEN
        RAISE EXCEPTION 'Une campagne lancée ne se modifie pas.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;
"""


class Migration(migrations.Migration):
    dependencies = [("crm", "0013_messages_automatiques_avis")]

    operations = [
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]
