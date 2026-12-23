from django.apps import AppConfig


class PmsConfig(AppConfig):
    name = "apps.pms"
    label = "pms"

    def ready(self):
        from apps.socle.services import credit as accounts
        from apps.socle.services import customers

        from .services import credit, guests, reservations, rooms, tariffs, waitlist

        accounts.add_source(credit.open_folios)
        # Les réservations bloquent une mise hors service, un archivage, et sont listées quand
        # la grille change (RG-PAR-05, RG-PAR-03, RG-TAR-02).
        for hooks, check in (
            (rooms.BLOCK_CONFLICTS, reservations.block_conflicts),
            (rooms.ARCHIVE_BLOCKERS, reservations.archive_blockers),
            (tariffs.RATE_IMPACT, reservations.rate_impact),
            (rooms.ROOM_FREED, waitlist.scan),
            (customers.MERGE_HANDLERS, guests.merged),
            (customers.ANONYMISATION_BLOCKERS, guests.anonymisation_blockers),
            (customers.ANONYMISATION_HANDLERS, guests.anonymised),
        ):
            if check not in hooks:
                hooks.append(check)
