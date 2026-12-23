"""RLS des repas compris pris au restaurant (lot V-L6 du POS)."""

from django.db import migrations

from apps.core.sql import composite, isolation


class Migration(migrations.Migration):
    dependencies = [("pms", "0029_imputation_repas")]

    operations = [
        migrations.RunSQL(isolation("pms_mealuse")),
        migrations.RunSQL(composite("pms_mealuse", "stay_id", "pms_stay")),
    ]
