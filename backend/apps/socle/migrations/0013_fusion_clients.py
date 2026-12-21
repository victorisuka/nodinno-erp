"""Fusion de clients : une pièce émise peut passer à la fiche conservée, et à elle seule.

Les déclencheurs d'immuabilité des factures (0010) et des encaissements (0012) figent le
client. La fusion (workflow 9.6) doit pourtant reporter les pièces : le client d'une pièce
émise ne peut changer que vers la fiche dans laquelle l'ancien a été fusionné. La copie figée
du nom (RG-CLI-05) ne change jamais.
"""

import importlib

from django.db import migrations

INVOICES = importlib.import_module("apps.socle.migrations.0010_isolation_avoirs")
PAYMENTS = importlib.import_module("apps.socle.migrations.0012_isolation_caisses")


def changed(columns):
    return " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in columns if c != "customer_id")


# Le client change seulement vers la fiche de fusion de l'ancien client.
MERGED = """(NEW.customer_id IS DISTINCT FROM OLD.customer_id AND NOT EXISTS (
        SELECT 1 FROM socle_customer
        WHERE id = OLD.customer_id AND status = 'fusionne' AND merged_into_id = NEW.customer_id))"""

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
    IF OLD.status <> 'brouillon'
       AND (NEW.status = 'brouillon' OR {changed(INVOICES.FROZEN)} OR {MERGED}) THEN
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

CREATE OR REPLACE FUNCTION socle_payment_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : un encaissement ne se supprime pas'
            USING ERRCODE = 'check_violation';
    END IF;
    IF {changed(PAYMENTS.FROZEN)} OR {MERGED} THEN
        RAISE EXCEPTION 'ENCAISSEMENT_IMMUABLE : un encaissement ne se modifie pas'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0012_isolation_caisses")]

    operations = [migrations.RunSQL(FUNCTIONS)]
