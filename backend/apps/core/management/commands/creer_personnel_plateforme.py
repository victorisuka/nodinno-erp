from django.core.management.base import BaseCommand, CommandError

from apps.core import catalogue
from apps.core.context import platform_context
from apps.core.errors_identity import Refused
from apps.core.services import platform


class Command(BaseCommand):
    help = "Crée un membre de l'équipe Nodinno (le premier Super Admin, notamment)."

    def add_arguments(self, parser):
        for name in ("email", "prenom", "nom"):
            parser.add_argument(f"--{name}", required=True)
        parser.add_argument(
            "--droits",
            default="tous",
            help="« tous », ou des codes séparés par des virgules : "
            + ", ".join(catalogue.PLATFORM_PERMISSIONS),
        )

    def handle(self, *args, **options):
        codes = (
            list(catalogue.PLATFORM_PERMISSIONS)
            if options["droits"] == "tous"
            else [c.strip() for c in options["droits"].split(",") if c.strip()]
        )
        try:
            with platform_context(None):
                _, password = platform.create_staff(
                    email=options["email"],
                    first_name=options["prenom"],
                    last_name=options["nom"],
                    permissions=codes,
                )
        except Refused as error:
            raise CommandError(str(error.detail)) from None
        self.stdout.write(
            f"Mot de passe provisoire (24 h, affiché une fois) : {password}\n"
            "La double authentification sera exigée avant d'ouvrir la console."
        )
