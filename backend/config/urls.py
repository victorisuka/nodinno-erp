from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

urlpatterns = [
    path("api/v1/", include("apps.core.urls")),
    # Console de l'équipe Nodinno, séparée de l'application cliente (spécifications 14.2).
    path("api/v1/platform/", include("apps.core.platform_urls")),
    # Chaque module métier a son préfixe (spécifications 6.5).
    path("api/v1/socle/", include("apps.socle.urls")),
    path("api/v1/pms/", include("apps.pms.urls")),
    path("api/v1/inventory/", include("apps.inventory.urls")),
    path("api/v1/purchasing/", include("apps.purchasing.urls")),
    path("api/v1/accounting/", include("apps.accounting.urls")),
    path("api/v1/pos/", include("apps.pos.urls")),
    path("api/v1/maintenance/", include("apps.maintenance.urls")),
    path("api/v1/laundry/", include("apps.laundry.urls")),
    path("api/v1/hr/", include("apps.hr.urls")),
    path("api/v1/crm/", include("apps.crm.urls")),
    # Après le CORE, qui garde `events` et `events/<id>` pour le journal des messages.
    path("api/v1/events/", include("apps.events.urls")),
]

if settings.DEBUG:
    urlpatterns.append(path("api/v1/schema/", SpectacularAPIView.as_view()))
