"""RLS des caisses et des bons cadeaux ; règles garanties par la base (sections 6.6 et 7).

- Un mouvement de caisse ne se modifie ni ne se supprime, et ne s'enregistre que dans une
  session ouverte (RG-CAI-03, RG-CAI-05).
- Une session validée est verrouillée, ses comptages aussi (RG-CAI-06).
- L'usage d'un bon ne dépasse jamais son solde, même par deux caisses à la fois (14.1).
- La session d'un encaissement est figée avec lui.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "socle_cashregister",
    "socle_cashsession",
    "socle_cashcount",
    "socle_cashmovement",
    "socle_giftcard",
    "socle_giftcarduse",
]
KEYS = [
    ("socle_cashregister", "establishment_id", "core_establishment"),
    ("socle_cashsession", "establishment_id", "core_establishment"),
    ("socle_cashsession", "register_id", "socle_cashregister"),
    ("socle_cashsession", "previous_id", "socle_cashsession"),
    ("socle_cashcount", "session_id", "socle_cashsession"),
    ("socle_cashmovement", "session_id", "socle_cashsession"),
    ("socle_cashmovement", "payment_id", "socle_payment"),
    ("socle_giftcard", "establishment_id", "core_establishment"),
    ("socle_giftcard", "customer_id", "socle_customer"),
    ("socle_giftcard", "sale_payment_id", "socle_payment"),
    ("socle_giftcarduse", "card_id", "socle_giftcard"),
    ("socle_giftcarduse", "payment_id", "socle_payment"),
    ("socle_payment", "cash_session_id", "socle_cashsession"),
]
# Colonnes figées d'un encaissement : celles de la migration 0008, plus sa session de caisse.
FROZEN = [
    "number",
    "establishment_id",
    "customer_id",
    "method_id",
    "amount",
    "currency",
    "main_currency",
    "exchange_rate",
    "received_at",
    "reference",
    "details",
    "origin_type",
    "origin_id",
    "idempotency_key",
    "cash_session_id",
]
CHANGED = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN)

TRIGGERS = f"""
CREATE OR REPLACE FUNCTION socle_payment_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : un encaissement ne se supprime pas'
            USING ERRCODE = 'check_violation';
    END IF;
    IF {CHANGED} THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : un encaissement ne se modifie pas'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION socle_cash_movement_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'CAISSE_IMMUABLE : un mouvement de caisse ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM socle_cashsession WHERE id = NEW.session_id AND status = 'ouverte')
    THEN
        RAISE EXCEPTION 'CAISSE_FERMEE : aucun mouvement hors d''une session ouverte'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cash_movement_check BEFORE INSERT OR UPDATE OR DELETE ON socle_cashmovement
    FOR EACH ROW EXECUTE FUNCTION socle_cash_movement_check();

CREATE FUNCTION socle_cash_session_locked() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'CAISSE_IMMUABLE : une session de caisse ne se supprime pas'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'validee' THEN
        RAISE EXCEPTION 'CAISSE_IMMUABLE : une session validée est verrouillée'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cash_session_locked BEFORE UPDATE OR DELETE ON socle_cashsession
    FOR EACH ROW EXECUTE FUNCTION socle_cash_session_locked();

CREATE FUNCTION socle_cash_count_locked() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM socle_cashsession
               WHERE id = COALESCE(NEW.session_id, OLD.session_id) AND status = 'validee')
       OR TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'CAISSE_IMMUABLE : comptage d''une session validée'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cash_count_locked BEFORE UPDATE OR DELETE ON socle_cashcount
    FOR EACH ROW EXECUTE FUNCTION socle_cash_count_locked();

CREATE FUNCTION socle_gift_card_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' OR NEW.code IS DISTINCT FROM OLD.code
       OR NEW.amount IS DISTINCT FROM OLD.amount OR NEW.currency IS DISTINCT FROM OLD.currency
       OR NEW.sale_payment_id IS DISTINCT FROM OLD.sale_payment_id THEN
        RAISE EXCEPTION 'BON_IMMUABLE : un bon cadeau ne se supprime ni ne se modifie'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER gift_card_check BEFORE UPDATE OR DELETE ON socle_giftcard
    FOR EACH ROW EXECUTE FUNCTION socle_gift_card_check();

CREATE FUNCTION socle_gift_card_use_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    card socle_giftcard%ROWTYPE;
    used numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'BON_IMMUABLE : l''usage d''un bon ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO card FROM socle_giftcard WHERE id = NEW.card_id FOR UPDATE;
    SELECT COALESCE(SUM(u.amount), 0) INTO used FROM socle_giftcarduse u
        JOIN socle_payment p ON p.id = u.payment_id
        WHERE u.card_id = NEW.card_id AND p.status <> 'contrepasse';
    IF card.cancelled_at IS NOT NULL OR used + NEW.amount > card.amount THEN
        RAISE EXCEPTION 'BON_INSUFFISANT : solde du bon cadeau dépassé'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER gift_card_use_check BEFORE INSERT OR UPDATE OR DELETE ON socle_giftcarduse
    FOR EACH ROW EXECUTE FUNCTION socle_gift_card_use_check();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0011_caisses_bons")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(TRIGGERS),
    ]
