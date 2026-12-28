"""Classement des heures : le repos à récupérer tient à une journée de la même organisation."""

from django.db import migrations

from apps.core.sql import composite


class Migration(migrations.Migration):
    dependencies = [("hr", "0012_classement_heures")]
    operations = [
        migrations.RunSQL(
            composite("hr_leavemovement", "timesheet_id", "hr_timesheetday"),
            migrations.RunSQL.noop,
        ),
    ]
