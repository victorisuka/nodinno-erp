from django.apps import AppConfig


class AccountingConfig(AppConfig):
    name = "apps.accounting"
    label = "accounting"

    def ready(self):
        from apps.core.services import legal_entities
        from apps.purchasing.services import invoices, suppliers
        from apps.socle.services import customers

        from .services import expenses, ledgers, payments, third_parties

        for hooks, handler in (
            (legal_entities.GUARDS, ledgers.guard),
            (customers.MERGE_HANDLERS, third_parties.merged),
            (customers.ANONYMISATION_HANDLERS, third_parties.anonymised),
            (suppliers.MERGE_HANDLERS, third_parties.supplier_merged),
            (invoices.NUMBER_CHECKS, expenses.number_check),
            (invoices.PAYMENT_GUARDS, payments.guard),
        ):
            if handler not in hooks:
                hooks.append(handler)
