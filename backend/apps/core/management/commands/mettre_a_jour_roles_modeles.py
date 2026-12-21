from django.core.management.base import BaseCommand

from apps.core.context import platform_context, tenant_context
from apps.core.models import Organisation
from apps.core.services import roles


class Command(BaseCommand):
    help = "Applique la dernière version des rôles modèles aux rôles restés tels quels."

    def handle(self, *args, **options):
        with platform_context(None):
            organisations = list(Organisation.objects.values_list("id", "code"))
        for organisation_id, code in organisations:
            with tenant_context(organisation_id=organisation_id):
                updated = roles.refresh_templates()
            self.stdout.write(f"{code} : {', '.join(updated) or 'rien à mettre à jour'}")
