"""RLS des groupes de facturation ; le groupe et le rang d'une part émise sont figés."""

import importlib

from django.db import migrations

from apps.core.sql import composite, isolation

MERGE = importlib.import_module("apps.socle.migrations.0013_fusion_clients")
FROZEN = [*MERGE.INVOICES.FROZEN, "billing_group_id", "part_number"]

FUNCTION = f"""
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
       AND (NEW.status = 'brouillon' OR {MERGE.changed(FROZEN)} OR {MERGE.MERGED}) THEN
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
"""


class Migration(migrations.Migration):
    dependencies = [("socle", "0016_factures_partagees")]

    operations = [
        migrations.RunSQL(isolation("socle_billinggroup")),
        migrations.RunSQL(
            composite("socle_billinggroup", "establishment_id", "core_establishment")
            + composite("socle_invoice", "billing_group_id", "socle_billinggroup")
        ),
        migrations.RunSQL(FUNCTION),
    ]
