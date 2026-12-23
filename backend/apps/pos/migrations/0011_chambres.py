"""Chambre du client : imputations et repas compris (lot V-L6)."""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_isolation_logo'),
        ('pos', '0010_isolation_fin_de_service'),
        ('socle', '0025_pourboires'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Inclusion',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('quantity', models.PositiveSmallIntegerField()),
                ('meal', models.CharField(choices=[('petit_dejeuner', 'Petit-déjeuner'), ('dejeuner', 'Déjeuner'), ('diner', 'Dîner')], max_length=20)),
                ('stay_id', models.UUIDField()),
                ('room', models.CharField(max_length=20)),
                ('guest', models.CharField(max_length=300)),
                ('uses', models.JSONField()),
                ('business_date', models.DateField()),
                ('withdrawn_at', models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name='RoomCharge',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('stay_id', models.UUIDField()),
                ('room', models.CharField(max_length=20)),
                ('guest', models.CharField(max_length=300)),
                ('hotel_date', models.DateField()),
                ('reversed_at', models.DateTimeField(blank=True, null=True)),
                ('reversal_reason', models.CharField(blank=True, max_length=200)),
                ('reversal_date', models.DateField(blank=True, null=True)),
            ],
        ),
        migrations.RemoveConstraint(
            model_name='bill',
            name='pos_bill_settled',
        ),
        migrations.AddField(
            model_name='bill',
            name='charged_to_room',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='menuitem',
            name='meal',
            field=models.CharField(blank=True, choices=[('petit_dejeuner', 'Petit-déjeuner'), ('dejeuner', 'Déjeuner'), ('diner', 'Dîner')], max_length=20),
        ),
        migrations.AlterField(
            model_name='bill',
            name='status',
            field=models.CharField(choices=[('ouverte', 'Open'), ('reglee', 'Settled'), ('annulee', 'Cancelled'), ('imputation_annulee', 'Room Reversed')], default='ouverte', max_length=20),
        ),
        migrations.AddConstraint(
            model_name='bill',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['reglee', 'imputation_annulee']), _negated=True), models.Q(('session__isnull', False), ('settled_at__isnull', False), ('settled_by__isnull', False), models.Q(models.Q(('charged_to_room', False), ('invoice__isnull', False)), models.Q(('charged_to_room', True), ('invoice__isnull', True)), models.Q(('charged_to_room', False), ('total', 0), models.Q(('reason', ''), _negated=True)), _connector='OR')), _connector='OR'), name='pos_bill_settled'),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='created_by',
            field=models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='hotel',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.establishment'),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='line',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='inclusions', to='pos.orderline'),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='organisation',
            field=models.ForeignKey(editable=False, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.organisation'),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='session',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='socle.cashsession'),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='updated_by',
            field=models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='inclusion',
            name='withdrawn_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='bill',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='room_charges', to='pos.bill'),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='created_by',
            field=models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='hotel',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.establishment'),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='organisation',
            field=models.ForeignKey(editable=False, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.organisation'),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='reversal_session',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='socle.cashsession'),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='reversed_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='roomcharge',
            name='updated_by',
            field=models.ForeignKey(editable=False, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddConstraint(
            model_name='inclusion',
            constraint=models.UniqueConstraint(fields=('organisation', 'id'), name='pos_inclusion_org_id'),
        ),
        migrations.AddConstraint(
            model_name='inclusion',
            constraint=models.CheckConstraint(condition=models.Q(('quantity__gt', 0)), name='pos_inclusion_quantity'),
        ),
        migrations.AddConstraint(
            model_name='roomcharge',
            constraint=models.UniqueConstraint(fields=('organisation', 'id'), name='pos_roomcharge_org_id'),
        ),
        migrations.AddConstraint(
            model_name='roomcharge',
            constraint=models.UniqueConstraint(fields=('organisation', 'bill'), name='pos_room_charge_once'),
        ),
        migrations.AddConstraint(
            model_name='roomcharge',
            constraint=models.CheckConstraint(condition=models.Q(('reversed_at__isnull', True), models.Q(('reversal_date__isnull', False), ('reversal_session__isnull', False), ('reversed_by__isnull', False), models.Q(('reversal_reason', ''), _negated=True)), _connector='OR'), name='pos_room_charge_reversal'),
        ),
    ]
