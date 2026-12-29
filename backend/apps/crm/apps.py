from django.apps import AppConfig


class CrmConfig(AppConfig):
    name = "apps.crm"
    label = "crm"

    def ready(self):
        from apps.pms.services import pre_registration, registration
        from apps.pos.services import loyalty as dining
        from apps.pos.services import pins
        from apps.socle.services import customers, invoices

        from .services import (
            arrival,
            birthdays,
            campaigns,
            complaints,
            consents,
            history,
            loyalty,
            notes,
            redemption,
            requests,
            reviews,
            segments,
            surveys,
            tastes,
        )

        for hooks, hook in (
            (customers.MERGE_HANDLERS, consents.merged),
            # Avant l'historique, qui efface le profil de la fiche fusionnée.
            (customers.MERGE_HANDLERS, birthdays.merged),
            (customers.MERGE_HANDLERS, history.merged),
            (customers.MERGE_HANDLERS, tastes.merged),
            (customers.MERGE_HANDLERS, notes.merged),
            (customers.MERGE_HANDLERS, requests.merged),
            (customers.MERGE_HANDLERS, complaints.merged),
            (customers.MERGE_HANDLERS, segments.merged),
            (customers.MERGE_HANDLERS, campaigns.merged),
            (customers.MERGE_HANDLERS, surveys.merged),
            (customers.MERGE_HANDLERS, reviews.merged),
            (customers.MERGE_HANDLERS, loyalty.merged),
            (customers.ANONYMISATION_HANDLERS, consents.anonymised),
            (customers.ANONYMISATION_HANDLERS, history.anonymised),
            (customers.ANONYMISATION_HANDLERS, requests.anonymised),
            (customers.ANONYMISATION_HANDLERS, complaints.anonymised),
            (customers.ANONYMISATION_HANDLERS, segments.anonymised),
            (customers.ANONYMISATION_HANDLERS, campaigns.anonymised),
            (customers.ANONYMISATION_HANDLERS, surveys.anonymised),
            (customers.ANONYMISATION_HANDLERS, reviews.anonymised),
            (customers.ANONYMISATION_HANDLERS, loyalty.anonymised),
            # Le PMS pose les questions d'accord sans connaître le CRM (10.1).
            (pre_registration.CONSENT_SOURCES, arrival.Online),
            (registration.CONSENT_SOURCES, arrival.printed),
            (pre_registration.WISH_SOURCES, arrival.Wishes),
            # Ni le Socle ni le point de vente ne connaissent le programme (8.4).
            (invoices.LOYALTY_HANDLERS, redemption.consume),
            (dining.DROPPED, redemption.dropped),
        ):
            if hook not in hooks:
                hooks.append(hook)
        # Un serveur identifié par son PIN peut faire utiliser les points, si son rôle le permet.
        pins.ALLOWED.add(redemption.REDEEM)
