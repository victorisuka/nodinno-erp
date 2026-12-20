from django.core.management.base import BaseCommand

from apps.core.services.organisations import create_organisation


class Command(BaseCommand):
    help = "Crée une organisation cliente (action de la plateforme, avant la console du lot 6)."

    def add_arguments(self, parser):
        for name in ("code", "nom", "pays", "fuseau", "devise", "contact", "email", "telephone"):
            parser.add_argument(f"--{name}", required=True)

    def handle(self, *args, **options):
        organisation = create_organisation(
            code=options["code"].strip().upper(),
            name=options["nom"],
            country=options["pays"],
            timezone=options["fuseau"],
            base_currency=options["devise"],
            contact_name=options["contact"],
            contact_email=options["email"],
            contact_phone=options["telephone"],
        )
        self.stdout.write(f"Organisation {organisation.code} créée.")
