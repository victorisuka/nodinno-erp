"""Pourboire d'un encaissement : à part du montant, et figé comme lui (décision 0051)."""

from importlib import import_module

from django.db import migrations, models

# Version en vigueur du verrou, qui laisse passer la fusion de clients.
MERGE = import_module("apps.socle.migrations.0013_fusion_clients")
START = "CREATE OR REPLACE FUNCTION socle_payment_immutable()"
END = "END $$;"
BEFORE = START + MERGE.FUNCTIONS.split(START)[1].split(END)[0] + END
FROZEN = "NEW.amount IS DISTINCT FROM OLD.amount"
AFTER = BEFORE.replace(FROZEN, f"{FROZEN} OR NEW.tip IS DISTINCT FROM OLD.tip")


class Migration(migrations.Migration):
    dependencies = [("socle", "0024_isolation_releves_envoyes")]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="tip",
            field=models.DecimalField(decimal_places=4, default=0, max_digits=18),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(("tip__gte", 0)), name="payment_tip_positive"
            ),
        ),
        migrations.RunSQL(AFTER, BEFORE),
    ]
