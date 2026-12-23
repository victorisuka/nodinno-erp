from django.apps import AppConfig


class AccountingConfig(AppConfig):
    name = "apps.accounting"
    label = "accounting"

    def ready(self):
        from apps.core.services import legal_entities

        from .services import ledgers

        if ledgers.guard not in legal_entities.GUARDS:
            legal_entities.GUARDS.append(ledgers.guard)
