"""RLS des opérations d'encaissement ; règles des avoirs et des libérations garanties par la base.

- Le motif d'un avoir est figé avec la pièce ; le total des avoirs d'une facture ne dépasse
  pas son total (RG-FAC-03).
- Une opération (contrepassation, remboursement) ne se modifie ni ne se supprime ; un
  remboursement ne dépasse pas la part libre de l'encaissement (RG-PAI-06).
- Une affectation négative libère une affectation existante, jamais plus que ce qui reste.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("socle_paymentoperation", "payment_id", "socle_payment"),
    ("socle_paymentoperation", "approval_id", "socle_approvalrequest"),
    ("socle_paymentallocation", "release_of_id", "socle_paymentallocation"),
    ("socle_paymentallocation", "credit_note_id", "socle_invoice"),
    ("socle_paymentallocation", "operation_id", "socle_paymentoperation"),
    ("socle_invoiceline", "original_line_id", "socle_invoiceline"),
]
# Colonnes figées d'une pièce émise : celles de la migration 0006, plus le motif d'avoir.
FROZEN = [
    "kind",
    "number",
    "number_value",
    "series_period",
    "legal_entity_id",
    "establishment_id",
    "customer_id",
    "currency",
    "main_currency",
    "exchange_rate",
    "issue_date",
    "due_date",
    "total_ht",
    "total_tax",
    "total",
    "customer_snapshot",
    "legal_snapshot",
    "template_version",
    "origin_type",
    "origin_id",
    "original_invoice_id",
    "reason",
]
CHANGED = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN)

FUNCTIONS = f"""
CREATE OR REPLACE FUNCTION socle_invoice_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    credited numeric;
    original_total numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'brouillon' THEN
            RAISE EXCEPTION 'FACTURE_IMMUABLE : une pièce émise ne se supprime pas'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.status <> 'brouillon' AND (NEW.status = 'brouillon' OR {CHANGED}) THEN
        RAISE EXCEPTION 'FACTURE_IMMUABLE : une pièce émise ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind = 'avoir' AND OLD.status = 'brouillon' AND NEW.status <> 'brouillon' THEN
        SELECT total INTO original_total FROM socle_invoice WHERE id = NEW.original_invoice_id;
        SELECT COALESCE(SUM(total), 0) INTO credited FROM socle_invoice
            WHERE original_invoice_id = NEW.original_invoice_id AND kind = 'avoir'
              AND status <> 'brouillon' AND id <> NEW.id;
        IF original_total IS NULL OR credited + NEW.total > original_total THEN
            RAISE EXCEPTION 'AVOIR_SUPERIEUR_FACTURE : total des avoirs trop élevé'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION socle_allocation_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    paid numeric;
    refunded numeric;
    allocated numeric;
    due numeric;
    credited numeric;
    covered numeric;
    payment_status text;
    invoice_status text;
    invoice_kind text;
    original socle_paymentallocation%ROWTYPE;
    released numeric;
    released_invoice numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : une affectation ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.release_of_id IS NOT NULL THEN
        SELECT * INTO original FROM socle_paymentallocation WHERE id = NEW.release_of_id;
        SELECT COALESCE(SUM(amount), 0), COALESCE(SUM(invoice_amount), 0)
            INTO released, released_invoice
            FROM socle_paymentallocation WHERE release_of_id = NEW.release_of_id;
        IF original.payment_id <> NEW.payment_id OR original.invoice_id <> NEW.invoice_id
           OR (NEW.credit_note_id IS NULL AND NEW.operation_id IS NULL)
           OR original.amount + released + NEW.amount < 0
           OR original.invoice_amount + released_invoice + NEW.invoice_amount < 0 THEN
            RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : libération au-delà de l''affectation'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT amount, status INTO paid, payment_status FROM socle_payment WHERE id = NEW.payment_id;
    SELECT total, status, kind INTO due, invoice_status, invoice_kind
        FROM socle_invoice WHERE id = NEW.invoice_id;
    IF payment_status NOT IN ('valide', 'partiellement_affecte') THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : encaissement non disponible'
            USING ERRCODE = 'check_violation';
    END IF;
    IF invoice_kind <> 'facture' OR invoice_status NOT IN ('emise', 'partiellement_reglee') THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : facture non due'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(amount), 0) INTO refunded FROM socle_paymentoperation
        WHERE payment_id = NEW.payment_id AND kind = 'remboursement';
    SELECT COALESCE(SUM(amount), 0) INTO allocated
        FROM socle_paymentallocation WHERE payment_id = NEW.payment_id;
    SELECT COALESCE(SUM(invoice_amount), 0) INTO covered
        FROM socle_paymentallocation WHERE invoice_id = NEW.invoice_id;
    SELECT COALESCE(SUM(total), 0) INTO credited FROM socle_invoice
        WHERE original_invoice_id = NEW.invoice_id AND kind = 'avoir' AND status <> 'brouillon';
    IF allocated + NEW.amount > paid - refunded OR covered + NEW.invoice_amount > due - credited THEN
        RAISE EXCEPTION 'AFFECTATION_EXCESSIVE : au-delà du disponible ou du dû'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION socle_operation_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    paid numeric;
    payment_status text;
    allocated numeric;
    refunded numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : une opération ne change plus'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT amount, status INTO paid, payment_status FROM socle_payment WHERE id = NEW.payment_id;
    IF payment_status IN ('saisi', 'contrepasse') THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : encaissement non validé ou déjà contrepassé'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(SUM(amount), 0) INTO refunded FROM socle_paymentoperation
        WHERE payment_id = NEW.payment_id AND kind = 'remboursement';
    IF NEW.kind = 'contrepassation' THEN
        IF refunded > 0 OR NEW.amount <> paid THEN
            RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : contrepassation impossible après remboursement'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT COALESCE(SUM(amount), 0) INTO allocated
        FROM socle_paymentallocation WHERE payment_id = NEW.payment_id;
    IF NEW.amount > paid - allocated - refunded THEN
        RAISE EXCEPTION 'REMBOURSEMENT_EXCESSIF : au-delà de la part libre de l''encaissement'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER payment_operation_check
    BEFORE INSERT OR UPDATE OR DELETE ON socle_paymentoperation
    FOR EACH ROW EXECUTE FUNCTION socle_operation_check();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0009_avoirs_operations")]

    operations = [
        migrations.RunSQL(isolation("socle_paymentoperation")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(FUNCTIONS),
    ]
