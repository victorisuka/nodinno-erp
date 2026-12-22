from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("socle", "0017_isolation_factures_partagees")]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="precomputed",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
