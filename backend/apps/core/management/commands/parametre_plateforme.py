import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.errors_identity import Refused
from apps.core.services import parameters


class Command(BaseCommand):
    help = "Fixe une valeur de la plateforme, en attendant la console (lot 6)."

    def add_arguments(self, parser):
        parser.add_argument("cle")
        parser.add_argument("valeur", help='en JSON : 30, true, "texte"')
        parser.add_argument("--verrouiller", action="store_true")

    def handle(self, *args, **options):
        try:
            value = json.loads(options["valeur"])
            parameters.set_platform(options["cle"], value, locked=options["verrouiller"])
        except (ValueError, Refused) as error:
            raise CommandError(str(getattr(error, "detail", error))) from None
        self.stdout.write(f"{options['cle']} = {options['valeur']}")
