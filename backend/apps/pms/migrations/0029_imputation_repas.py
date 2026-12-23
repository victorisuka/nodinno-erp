"""Imputation des additions sur la chambre et repas compris dans un plan (lot V-L6 du POS)."""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_isolation_logo'),
        ('pms', '0028_langue_documents'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='rateplan',
            name='meals',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='stay',
            name='room_charges',
            field=models.CharField(choices=[('permise', 'Allowed'), ('bloquee', 'Blocked'), ('au_dela_du_plafond', 'Over Limit')], default='permise', max_length=20),
        ),
        migrations.AddField(
            model_name='stay',
            name='room_charges_reason',
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.CreateModel(
            name='MealUse',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('day', models.DateField()),
                ('meal', models.CharField(choices=[('petit_dejeuner', 'petit-déjeuner'), ('dejeuner', 'déjeuner'), ('diner', 'dîner')], max_length=20)),
                ('person', models.PositiveSmallIntegerField()),
                ('released_at', models.DateTimeField(blank=True, null=True)),
                ('created_by', models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organisation', models.ForeignKey(editable=False, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.organisation')),
                ('stay', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='meal_uses', to='pms.stay')),
                ('updated_by', models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('organisation', 'id'), name='meal_use_org_id'), models.UniqueConstraint(condition=models.Q(('released_at__isnull', True)), fields=('organisation', 'stay', 'day', 'meal', 'person'), name='meal_use_once')],
            },
        ),
    ]
