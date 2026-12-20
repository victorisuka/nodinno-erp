from django.core.management.base import BaseCommand, CommandError

from apps.core import manifest
from apps.core.context import tenant_context
from apps.core.models import Establishment, LegalEntity
from apps.core.services import establishments, identity
from apps.core.services.legal_entities import create_legal_entity


class Command(BaseCommand):
    help = "Crée un établissement en brouillon (l'écran Établissements fait de même)."

    def add_arguments(self, parser):
        for name in ("organisation", "code", "nom"):
            parser.add_argument(f"--{name}", required=True)
        parser.add_argument("--type", choices=manifest.TYPES, default=manifest.HOTEL)
        parser.add_argument("--adresse", default="")
        parser.add_argument("--parent", help="code de l'établissement qui l'abrite")

    def handle(self, *args, **options):
        organisation = identity.find_organisation(options["organisation"])
        if organisation is None:
            raise CommandError("Organisation inconnue.")
        with tenant_context(organisation_id=organisation.id):
            entity = LegalEntity.objects.filter(status="active").first() or create_legal_entity(
                legal_name=organisation.name,
                legal_form="À compléter",
                legal_identifiers=[{"type": "À compléter", "value": "À compléter"}],
                head_office_address="À compléter",
                accounting_currency=organisation.base_currency,
            )
            parent_id = None
            if options["parent"]:
                parent = Establishment.objects.filter(code=options["parent"].upper()).first()
                if parent is None:
                    raise CommandError("Parent inconnu.")
                parent_id = parent.pk
            establishment = establishments.create(
                code=options["code"],
                name=options["nom"],
                type=options["type"],
                legal_entity_id=entity.pk,
                parent_id=parent_id,
                address=options["adresse"],
            )
        self.stdout.write(f"Établissement {establishment.code} créé en brouillon.")
