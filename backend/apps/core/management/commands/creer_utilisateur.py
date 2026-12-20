from django.core.management.base import BaseCommand, CommandError

from apps.core.context import tenant_context
from apps.core.models import Establishment, Role
from apps.core.services import accounts, identity, roles


class Command(BaseCommand):
    help = "Invite par e-mail (--email) ou crée un compte local (--identifiant)."

    def add_arguments(self, parser):
        parser.add_argument("--organisation", required=True, help="code de l'organisation")
        parser.add_argument("--prenom", required=True)
        parser.add_argument("--nom", required=True)
        parser.add_argument("--role", required=True, help="code du rôle")
        parser.add_argument(
            "--etablissement", action="append", default=[], help="code ; sinon toute l'organisation"
        )
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--email")
        group.add_argument("--identifiant")

    def handle(self, *args, **options):
        organisation = identity.find_organisation(options["organisation"])
        if organisation is None:
            raise CommandError("Organisation inconnue.")
        names = {"first_name": options["prenom"], "last_name": options["nom"]}
        with tenant_context(organisation_id=organisation.id):
            role = Role.objects.filter(code=options["role"]).first()
            if role is None:
                codes = ", ".join(Role.objects.values_list("code", flat=True))
                raise CommandError(f"Rôle inconnu. Rôles disponibles : {codes}")
            codes = options["etablissement"]
            ids = list(Establishment.objects.filter(code__in=codes).values_list("id", flat=True))
            if len(ids) != len(set(codes)):
                raise CommandError("Établissement inconnu.")
            if options["email"]:
                membership = accounts.invite(email=options["email"], **names)
                message = "Invitation envoyée."
            else:
                membership, password = accounts.create_local_account(
                    username=options["identifiant"], **names
                )
                message = f"Mot de passe provisoire (24 h, affiché une fois) : {password}"
            roles.assign(
                actor=None,
                membership_id=membership.pk,
                role_id=role.pk,
                scope="etablissements" if ids else "organisation",
                establishment_ids=ids,
            )
            self.stdout.write(message)
