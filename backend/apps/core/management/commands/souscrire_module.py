from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.services import identity, modules


class Command(BaseCommand):
    help = "Ouvre un module à une organisation, en attendant la console plateforme (lot 6)."

    def add_arguments(self, parser):
        parser.add_argument("--organisation", required=True)
        parser.add_argument("--module", required=True, choices=sorted(catalogue.MODULES))
        parser.add_argument("--debut", default=None, help="AAAA-MM-JJ, aujourd'hui par défaut")
        parser.add_argument("--fin", default=None, help="dernier jour inclus, AAAA-MM-JJ")

    def handle(self, *args, **options):
        organisation = identity.find_organisation(options["organisation"])
        if organisation is None:
            raise CommandError("Organisation inconnue.")
        starts_on = (
            date.fromisoformat(options["debut"]) if options["debut"] else timezone.localdate()
        )
        ends_on = date.fromisoformat(options["fin"]) if options["fin"] else None
        with tenant_context(organisation_id=organisation.id):
            modules.subscribe(options["module"], starts_on=starts_on, ends_on=ends_on)
        self.stdout.write(f"Module {options['module']} souscrit.")
