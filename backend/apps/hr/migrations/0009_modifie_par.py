"""Lignes figées : une autre personne peut les faire avancer.

« Modifié par » suit chaque écriture, comme « modifié le ». Le figer empêchait une seconde personne
de suspendre un contrat signé ou de publier la version suivante d'un planning.
"""

from django.db import migrations

FROZEN = (
    "hr_contract_frozen",
    "hr_contractversion_frozen",
    "hr_socialrule_frozen",
    "hr_schedule_frozen",
    "hr_shift_frozen",
)
RULES = "\n".join(
    f"""
DO $do$
DECLARE body text := pg_get_functiondef('{name}()'::regprocedure);
BEGIN
    IF position('''updated_by_id''' IN body) = 0 THEN
        EXECUTE replace(body, '''updated_at'']', '''updated_at'', ''updated_by_id'']');
    END IF;
END $do$;"""
    for name in FROZEN
)


class Migration(migrations.Migration):
    dependencies = [("hr", "0008_isolation_conges")]
    operations = [migrations.RunSQL(RULES, migrations.RunSQL.noop)]
