from django.core.management.base import BaseCommand, CommandError

from apps.core.context import tenant_context
from apps.core.models import Establishment, LegalEntity
from apps.core.services import audit, identity, rights
from apps.core.services.legal_entities import create_legal_entity


class Command(BaseCommand):
    help = "Crée un établissement, en attendant les écrans du lot 4."

    def add_arguments(self, parser):
        for name in ("organisation", "code", "nom"):
            parser.add_argument(f"--{name}", required=True)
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
            parent = None
            if options["parent"]:
                parent = Establishment.objects.filter(code=options["parent"], parent=None).first()
                if parent is None:
                    raise CommandError("Parent inconnu, ou lui-même rattaché.")
            establishment = Establishment.objects.create(
                code=options["code"], name=options["nom"], legal_entity=entity, parent=parent
            )
            audit.record("establishment.create", establishment)
            rights.invalidate()
        self.stdout.write(f"Établissement {establishment.code} créé.")
