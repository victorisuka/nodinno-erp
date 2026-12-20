from uuid import uuid4

from ..context import current, tenant_context
from ..models import Organisation
from . import audit, roles


def create_organisation(**fields) -> Organisation:
    """Réservé à la plateforme (RG-ORG-01)."""
    organisation = Organisation(id=uuid4(), **fields)
    with tenant_context(organisation_id=organisation.id, user_id=current().user_id):
        organisation.full_clean(validate_unique=False, validate_constraints=False)
        organisation.save(force_insert=True)
        audit.record("organisation.create", organisation, after=audit.snapshot(organisation))
        roles.copy_templates()
    return organisation
