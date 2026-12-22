from django.apps import AppConfig


class SocleConfig(AppConfig):
    name = "apps.socle"
    label = "socle"

    def ready(self):
        from .services import customers, payments, reminders, statement_sendings

        # Solde dû ou crédit disponible : l'anonymisation attend (RG-CLI-08).
        if payments.anonymisation_blockers not in customers.ANONYMISATION_BLOCKERS:
            customers.ANONYMISATION_BLOCKERS.append(payments.anonymisation_blockers)
        for forget in (reminders.forget, statement_sendings.forget):
            if forget not in customers.ANONYMISATION_HANDLERS:
                customers.ANONYMISATION_HANDLERS.append(forget)
