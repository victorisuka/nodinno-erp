from django.apps import AppConfig


class CrmConfig(AppConfig):
    name = "apps.crm"
    label = "crm"

    def ready(self):
        from apps.pms.services import pre_registration, registration
        from apps.socle.services import customers

        from .services import arrival, consents, history

        for hooks, hook in (
            (customers.MERGE_HANDLERS, consents.merged),
            (customers.MERGE_HANDLERS, history.merged),
            (customers.ANONYMISATION_HANDLERS, consents.anonymised),
            (customers.ANONYMISATION_HANDLERS, history.anonymised),
            # Le PMS pose les questions d'accord sans connaître le CRM (10.1).
            (pre_registration.CONSENT_SOURCES, arrival.Online),
            (registration.CONSENT_SOURCES, arrival.printed),
        ):
            if hook not in hooks:
                hooks.append(hook)
