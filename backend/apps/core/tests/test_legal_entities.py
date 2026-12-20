import pytest
from django.core.exceptions import ValidationError

from apps.core.context import tenant_context
from apps.core.models import AuditLog, LegalEntity
from apps.core.services import legal_entities as service

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def test_update_is_audited_with_before_and_after(alpha):
    service.update_legal_entity(alpha.entity.id, expected_version=1, legal_name="Nouveau")
    log = AuditLog.objects.get(action="legal_entity.edit")
    assert log.before["legal_name"] == "Société ALPHA"
    assert log.after["legal_name"] == "Nouveau"
    assert log.actor_id == alpha.user.id
    assert LegalEntity.objects.get().updated_by_id == alpha.user.id


def test_stale_version_is_refused(alpha):
    # L'entité du fixture porte un hôtel en service : on archive une entité libre.
    free = service.create_legal_entity(
        legal_name="Libre",
        legal_form="SA",
        legal_identifiers=[{"type": "RCCM", "value": "1"}],
        head_office_address="Rue",
        accounting_currency="USD",
    )
    service.archive_legal_entity(free.id, expected_version=1)
    with pytest.raises(service.VersionConflict):
        service.update_legal_entity(free.id, expected_version=1, legal_name="x")
    assert LegalEntity.objects.get(pk=free.pk).status == "archivee"


def test_foreign_entity_cannot_be_changed(alpha, tenants):
    with pytest.raises(LegalEntity.DoesNotExist):
        service.archive_legal_entity(tenants[1].entity.id, expected_version=1)


def test_protected_fields_and_invalid_values_are_refused(alpha):
    with pytest.raises(ValueError):
        service.update_legal_entity(alpha.entity.id, expected_version=1, organisation_id=None)
    with pytest.raises(ValidationError):
        service.update_legal_entity(alpha.entity.id, expected_version=1, legal_name="")
    assert LegalEntity.objects.get().version == 1
