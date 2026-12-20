import json

from django.core.serializers.json import DjangoJSONEncoder
from django.forms.models import model_to_dict

from .. import context
from ..models import AuditLog


def snapshot(instance) -> dict:
    data = model_to_dict(instance)
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def record(action: str, instance, *, before=None, after=None) -> None:
    """À appeler dans la même transaction que l'action."""
    current = context.current()
    AuditLog.objects.create(
        organisation_id=current.organisation_id,
        actor_id=current.user_id,
        action=action,
        object_type=instance._meta.model_name,
        object_id=instance.pk,
        before=before,
        after=after,
        ip_address=context.client_ip.get(),
        support_access_id=context.support_access_id.get(),
        correlation_id=context.get_correlation_id(),
    )
