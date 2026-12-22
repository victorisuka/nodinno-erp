"""RLS des folios et des charges ; une charge postée ne se modifie ni ne se supprime.

RG-FOL-02 : la base refuse toute mise à jour et toute suppression d'une charge. La correction
est une charge inverse avec motif, ajoutée par le service des folios.
"""

from django.db import migrations

from apps.core.sql import composite, isolation

KEYS = [
    ("pms_folio", "stay_id", "pms_stay"),
    ("pms_folio", "payer_id", "socle_customer"),
    ("pms_folio", "invoice_id", "socle_invoice"),
    ("pms_charge", "stay_id", "pms_stay"),
    ("pms_charge", "folio_id", "pms_folio"),
    ("pms_charge", "reverses_id", "pms_charge"),
]
IMMUTABLE = """
CREATE FUNCTION pms_charge_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Une charge postée est immuable : corrigez-la par une charge inverse.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER charge_immutable BEFORE UPDATE OR DELETE ON pms_charge
    FOR EACH ROW EXECUTE FUNCTION pms_charge_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("pms", "0009_folios")]

    operations = [
        migrations.RunSQL(isolation("pms_folio") + isolation("pms_charge")),
        migrations.RunSQL("".join(composite(*key) for key in KEYS)),
        migrations.RunSQL(IMMUTABLE),
    ]
