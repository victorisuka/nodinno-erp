from django.apps import AppConfig


class AccountingConfig(AppConfig):
    name = "apps.accounting"
    label = "accounting"

    def ready(self):
        from apps.core.services import legal_entities
        from apps.socle.services import customers

        from .services import ledgers, third_parties

        for hooks, handler in (
            (legal_entities.GUARDS, ledgers.guard),
            (customers.MERGE_HANDLERS, third_parties.merged),
            (customers.ANONYMISATION_HANDLERS, third_parties.anonymised),
        ):
            if handler not in hooks:
                hooks.append(handler)
