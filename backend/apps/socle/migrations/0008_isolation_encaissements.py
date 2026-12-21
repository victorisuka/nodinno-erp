"""RLS des encaissements et règles garanties par la base (spécifications du Socle, 12.2).

Un encaissement ne se supprime pas et ses montants ne changent plus ; une affectation ne se
modifie ni ne se supprime. La somme des affectations ne dépasse ni le montant encaissé, ni
le total de la facture : la base le vérifie en plus du service (RG-PAI-01, RG-PAI-02).
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = ["socle_paymentmethod", "socle_payment", "socle_paymentallocation"]
KEYS = [
    ("socle_paymentmethod", "establishment_id", "core_establishment"),
    ("socle_payment", "establishment_id", "core_establishment"),
    ("socle_payment", "customer_id", "socle_customer"),
    ("socle_payment", "method_id", "socle_paymentmethod"),
    ("socle_payment", "receipt_id", "core_storedfile"),
    ("socle_paymentallocation", "payment_id", "socle_payment"),
    ("socle_paymentallocation", "invoice_id", "socle_invoice"),
]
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
]
CHANGED = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN)

TRIGGERS = f"""
CREATE FUNCTION socle_payment_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER payment_immutable BEFORE UPDATE OR DELETE ON socle_payment
    FOR EACH ROW EXECUTE FUNCTION socle_payment_immutable();

CREATE FUNCTION socle_allocation_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    paid numeric;
    allocated numeric;
    due numeric;
    covered numeric;
    payment_status text;
    invoice_status text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : une affectation ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT amount, status INTO paid, payment_status FROM socle_payment WHERE id = NEW.payment_id;
    SELECT total, status INTO due, invoice_status FROM socle_invoice WHERE id = NEW.invoice_id;
    IF payment_status NOT IN ('valide', 'partiellement_affecte') THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : encaissement non disponible'
            USING ERRCODE = 'check_violation';
    END IF;
    IF invoice_status NOT IN ('emise', 'partiellement_reglee') THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : facture non due'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(amount), 0) INTO allocated
        FROM socle_paymentallocation WHERE payment_id = NEW.payment_id;
    SELECT COALESCE(SUM(invoice_amount), 0) INTO covered
        FROM socle_paymentallocation WHERE invoice_id = NEW.invoice_id;
    IF allocated + NEW.amount > paid OR covered + NEW.invoice_amount > due THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : au-delà du disponible ou du dû'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER payment_allocation_check
    BEFORE INSERT OR UPDATE OR DELETE ON socle_paymentallocation
    FOR EACH ROW EXECUTE FUNCTION socle_allocation_check();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0007_encaissements")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(TRIGGERS),
    ]
