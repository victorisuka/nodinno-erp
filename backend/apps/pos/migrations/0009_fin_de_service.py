"""Fin de service : caisse des annulations et des remboursements, rapport figé (lot V-L5)."""

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

# Lignes déjà écrites : la caisse de leur commande, la date de leur règlement. Le propriétaire
# des tables passe outre la RLS et les verrous le temps de la reprise, puis tout est reposé.
FILL = """
ALTER TABLE pos_cancellation NO FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_orderline NO FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_order NO FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_billrefund NO FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_bill NO FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_cancellation DISABLE TRIGGER USER;
ALTER TABLE pos_billrefund DISABLE TRIGGER USER;
UPDATE pos_cancellation c SET session_id = o.session_id
    FROM pos_orderline l JOIN pos_order o ON o.id = l.order_id WHERE l.id = c.line_id;
UPDATE pos_billrefund r SET business_date = b.business_date
    FROM pos_bill b WHERE b.id = r.bill_id;
SET CONSTRAINTS ALL IMMEDIATE;
SET CONSTRAINTS ALL DEFERRED;
ALTER TABLE pos_cancellation ENABLE TRIGGER USER;
ALTER TABLE pos_billrefund ENABLE TRIGGER USER;
ALTER TABLE pos_cancellation FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_orderline FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_order FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_billrefund FORCE ROW LEVEL SECURITY;
ALTER TABLE pos_bill FORCE ROW LEVEL SECURITY;
"""


def session(**options):
    return models.ForeignKey(
        on_delete=django.db.models.deletion.PROTECT,
        related_name="+",
        to="socle.cashsession",
        **options,
    )


def user():
    return models.ForeignKey(
        editable=False,
        null=True,
        on_delete=django.db.models.deletion.PROTECT,
        related_name="+",
        to=settings.AUTH_USER_MODEL,
    )


class Migration(migrations.Migration):
    dependencies = [("pos", "0008_isolation_additions"), ("socle", "0025_pourboires"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]

    operations = [
        migrations.AddField("billrefund", "business_date", models.DateField(null=True)),
        migrations.AddField("billrefund", "session", session(blank=True, null=True)),
        migrations.AddField("cancellation", "session", session(null=True)),
        migrations.RunSQL(FILL, migrations.RunSQL.noop),
        migrations.AlterField("billrefund", "business_date", models.DateField()),
        migrations.AlterField("cancellation", "session", session()),
        migrations.CreateModel(
            name="SessionReport",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("content", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("session", session()),
                ("created_by", user()),
                ("updated_by", user()),
                (
                    "organisation",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="core.organisation",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            "sessionreport",
            models.UniqueConstraint(fields=("organisation", "id"), name="pos_sessionreport_org_id"),
        ),
        migrations.AddConstraint(
            "sessionreport",
            models.UniqueConstraint(
                fields=("organisation", "session"), name="pos_session_report_once"
            ),
        ),
    ]
