from django.apps import AppConfig


class PmsConfig(AppConfig):
    name = "apps.pms"
    label = "pms"

    def ready(self):
        from .services import reservations, rooms, tariffs, waitlist

        # Les réservations bloquent une mise hors service, un archivage, et sont listées quand
        # la grille change (RG-PAR-05, RG-PAR-03, RG-TAR-02).
        for hooks, check in (
            (rooms.BLOCK_CONFLICTS, reservations.block_conflicts),
            (rooms.ARCHIVE_BLOCKERS, reservations.archive_blockers),
            (tariffs.RATE_IMPACT, reservations.rate_impact),
            (rooms.ROOM_FREED, waitlist.scan),
        ):
            if check not in hooks:
                hooks.append(check)
