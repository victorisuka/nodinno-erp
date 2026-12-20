from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"

    def ready(self):
        from django.contrib.auth.models import update_last_login
        from django.contrib.auth.signals import user_logged_in

        # Ce récepteur écrit hors contexte, ce que la RLS refuse : le service s'en charge.
        user_logged_in.disconnect(update_last_login, dispatch_uid="update_last_login")
