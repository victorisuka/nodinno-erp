"""RLS des factures et immuabilité garantie par la base (spécifications du Socle, 12.2).

Le service refuse déjà toute modification d'une pièce émise ; ces déclencheurs la refusent
aussi pour une requête qui contournerait le service.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

TABLES = [
    "socle_invoice",
    "socle_invoiceline",
    "socle_invoicelinetax",
    "socle_documenttemplate",
    "socle_approvalrequest",
]
KEYS = [
    ("socle_invoice", "legal_entity_id", "core_legalentity"),
    ("socle_invoice", "establishment_id", "core_establishment"),
    ("socle_invoice", "customer_id", "socle_customer"),
    ("socle_invoice", "original_invoice_id", "socle_invoice"),
    ("socle_invoice", "pdf_id", "core_storedfile"),
    ("socle_invoiceline", "invoice_id", "socle_invoice"),
    ("socle_invoicelinetax", "line_id", "socle_invoiceline"),
    ("socle_documenttemplate", "legal_entity_id", "core_legalentity"),
]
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
]
CHANGED = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in FROZEN)

TRIGGERS = f"""
CREATE FUNCTION socle_invoice_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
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
    RETURN NEW;
END $$;
CREATE TRIGGER invoice_immutable BEFORE UPDATE OR DELETE ON socle_invoice
    FOR EACH ROW EXECUTE FUNCTION socle_invoice_immutable();

CREATE FUNCTION socle_invoice_line_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent uuid;
BEGIN
    IF TG_TABLE_NAME = 'socle_invoicelinetax' THEN
        SELECT invoice_id INTO parent FROM socle_invoiceline
            WHERE id = COALESCE(NEW.line_id, OLD.line_id);
    ELSE
        parent := COALESCE(NEW.invoice_id, OLD.invoice_id);
    END IF;
    IF EXISTS (SELECT 1 FROM socle_invoice WHERE id = parent AND status <> 'brouillon') THEN
        RAISE EXCEPTION 'FACTURE_IMMUABLE : les lignes d''une pièce émise ne changent plus'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN COALESCE(NEW, OLD);
END $$;
CREATE TRIGGER invoice_line_immutable BEFORE INSERT OR UPDATE OR DELETE ON socle_invoiceline
    FOR EACH ROW EXECUTE FUNCTION socle_invoice_line_immutable();
CREATE TRIGGER invoice_line_tax_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON socle_invoicelinetax
    FOR EACH ROW EXECUTE FUNCTION socle_invoice_line_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0005_factures"), ("core", "0016_isolation_fichiers")]

    operations = [
        migrations.RunSQL("".join(isolation(t) for t in TABLES)),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(TRIGGERS),
    ]
