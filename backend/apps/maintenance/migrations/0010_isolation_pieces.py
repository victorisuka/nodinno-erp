"""Pièces, coûts et périodes bloquées : RLS, clés composées, lignes figées avec l'ordre."""

from django.db import migrations

from apps.core.sql import composite, isolation

ORDER, BLOCK = "maintenance_workorder", "maintenance_roomblock"
PART, EXPENSE, PURCHASE, PERIOD = TABLES = [
    f"maintenance_{name}" for name in ("orderpart", "orderexpense", "orderpurchase", "blockedperiod")
]
KEYS = [
    (PART, "order_id", ORDER),
    (EXPENSE, "order_id", ORDER),
    (PURCHASE, "order_id", ORDER),
    (PERIOD, "block_id", BLOCK),
]
# Une demande d'achat reste ouverte aux nouvelles de sa livraison, même après la clôture.
RULES = "".join(
    f"""
CREATE TRIGGER order_part_frozen BEFORE INSERT OR UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION maintenance_order_part_frozen();
"""
    for table in (PART, EXPENSE)
)
# Une chambre déjà bloquée le jour de cette mise à jour : on ne connaît que la période demandée.
PAST = [
    # Le propriétaire des tables lit les blocages de toutes les organisations.
    f"ALTER TABLE {BLOCK} NO FORCE ROW LEVEL SECURITY",
    f"""
    INSERT INTO {PERIOD}
        (id, created_at, updated_at, organisation_id, block_id, start_date, end_date)
    SELECT gen_random_uuid(), now(), now(), organisation_id, id, start_date, NULL
    FROM {BLOCK} WHERE status = 'bloquee'
    """,
    # Les contrôles différés s'exécutent avant de retoucher les tables.
    "SET CONSTRAINTS ALL IMMEDIATE",
    f"ALTER TABLE {BLOCK} FORCE ROW LEVEL SECURITY",
]


class Migration(migrations.Migration):
    dependencies = [("maintenance", "0009_pieces_couts")]

    operations = [
        migrations.RunSQL(PAST),
        *(migrations.RunSQL(isolation(table)) for table in TABLES),
        *(migrations.RunSQL(composite(*key)) for key in KEYS),
        migrations.RunSQL(RULES),
    ]
