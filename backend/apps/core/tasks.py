from celery import Task

from .context import tenant_context


class TenantTask(Task):
    """Base des tâches d'une organisation (RG-TEN-03).

    Usage : `@shared_task(base=TenantTask)`, puis `.delay(organisation_id=..., ...)`.
    """

    # Sans cela, `.delay()` refuse l'argument organisation_id, absent de la signature des tâches.
    typing = False

    def __call__(self, *args, organisation_id=None, **kwargs):
        if not organisation_id:
            raise ValueError("Tâche sans organisation.")
        with tenant_context(organisation_id=organisation_id):
            return super().__call__(*args, **kwargs)
