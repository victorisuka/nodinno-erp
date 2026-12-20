from django.core.management.base import BaseCommand, CommandError

from apps.core.context import tenant_context
from apps.core.services import accounts, identity


class Command(BaseCommand):
    help = "Invite par e-mail (--email) ou crée un compte local (--identifiant)."

    def add_arguments(self, parser):
        parser.add_argument("--organisation", required=True, help="code de l'organisation")
        parser.add_argument("--prenom", required=True)
        parser.add_argument("--nom", required=True)
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--email")
        group.add_argument("--identifiant")

    def handle(self, *args, **options):
        organisation = identity.find_organisation(options["organisation"])
        if organisation is None:
            raise CommandError("Organisation inconnue.")
        names = {"first_name": options["prenom"], "last_name": options["nom"]}
        with tenant_context(organisation_id=organisation.id):
            if options["email"]:
                accounts.invite(email=options["email"], **names)
                self.stdout.write("Invitation envoyée.")
            else:
                _, password = accounts.create_local_account(
                    username=options["identifiant"], **names
                )
                self.stdout.write(f"Mot de passe provisoire (24 h, affiché une fois) : {password}")
