"""Barrières de base de données (spécifications CORE, 4.2 et 15.2)."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.context import current, tenant_context
from apps.core.models import AuditLog, LegalEntity, Membership, Organisation
from apps.core.tasks import TenantTask
from config.celery import app as celery_app

pytestmark = pytest.mark.django_db

CLIENT_TABLES = ["core_organisation", "core_membership", "core_legalentity", "core_auditlog"]
IDENTITY_TABLES = ["core_user", "core_usermfa", "core_passwordresettoken", "core_invitation"]


def sql(query, params=None):
    with connection.cursor() as cursor:
        cursor.execute(query, params)
        return cursor.fetchall() if cursor.description else cursor.rowcount


@pytest.mark.parametrize("table", CLIENT_TABLES)
def test_raw_query_without_context_returns_nothing(tenants, table):
    assert sql(f"SELECT * FROM {table}") == []  # noqa: S608


@pytest.mark.parametrize("table", IDENTITY_TABLES)
def test_identity_tables_show_nothing_without_context(tenants, table):
    assert sql(f"SELECT * FROM {table}") == []  # noqa: S608
    assert sql(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s", [table]
    ) == [(True, True)]


def test_an_organisation_sees_only_its_members(tenants):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        assert sql("SELECT id FROM core_user") == [(alpha.user.id,)]


def test_every_client_table_forces_rls():
    unprotected = sql(
        "SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid"
        " WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace"
        " AND a.attname = 'organisation_id' AND NOT a.attisdropped"
        " AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"
    )
    assert unprotected == []


@pytest.mark.parametrize("table", CLIENT_TABLES[1:])
def test_raw_query_sees_only_its_organisation(tenants, table):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        rows = sql(f"SELECT DISTINCT organisation_id FROM {table}")  # noqa: S608
    assert rows == [(alpha.organisation.id,)]


def test_orm_without_context_returns_nothing(tenants):
    assert list(LegalEntity.objects.all()) == []
    assert list(LegalEntity.unscoped.all()) == []


def test_raw_writes_cannot_reach_another_organisation(tenants):
    alpha, beta = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        assert (
            sql("UPDATE core_legalentity SET legal_name = 'x' WHERE id = %s", [beta.entity.id]) == 0
        )
        assert sql("DELETE FROM core_legalentity WHERE id = %s", [beta.entity.id]) == 0
        with pytest.raises(DatabaseError), transaction.atomic():
            sql(
                "UPDATE core_legalentity SET organisation_id = %s WHERE id = %s",
                [beta.organisation.id, alpha.entity.id],
            )


def test_orm_refuses_to_write_for_another_organisation(tenants):
    alpha, beta = tenants
    with tenant_context(organisation_id=alpha.organisation.id), pytest.raises(PermissionError):
        Membership(user=beta.user, organisation=beta.organisation).save()


def test_person_without_chosen_organisation_sees_only_their_memberships(tenants):
    alpha, _ = tenants
    with tenant_context(user_id=alpha.user.id):
        assert [m.organisation_id for m in Membership.unscoped.all()] == [alpha.organisation.id]
        assert [o.code for o in Organisation.objects.all()] == ["ALPHA"]


def test_context_is_restored_after_nested_blocks(tenants):
    alpha, beta = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        with tenant_context(organisation_id=beta.organisation.id):
            assert LegalEntity.objects.get().id == beta.entity.id
        assert LegalEntity.objects.get().id == alpha.entity.id
        assert [r[0] for r in sql("SELECT id FROM core_legalentity")] == [alpha.entity.id]
    assert current().organisation_id is None
    assert sql("SELECT * FROM core_legalentity") == []


def test_organisation_code_is_frozen(tenants):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        with pytest.raises(DatabaseError), transaction.atomic():
            Organisation.objects.filter(pk=alpha.organisation.id).update(code="AUTRE")


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_audit_log_is_append_only(tenants, operation):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        with pytest.raises(DatabaseError), transaction.atomic():
            logs = AuditLog.objects.all()
            logs.update(action="x") if operation == "update" else logs.delete()


def test_task_requires_an_organisation_and_sets_it(tenants):
    alpha, _ = tenants

    @celery_app.task(base=TenantTask, name="test.count_entities")
    def count_entities():
        return [str(e.id) for e in LegalEntity.objects.all()]

    with pytest.raises(ValueError):
        count_entities.delay().get()
    result = count_entities.delay(organisation_id=str(alpha.organisation.id))
    assert result.get() == [str(alpha.entity.id)]
    assert current().organisation_id is None
