from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

urlpatterns = [
    path("api/v1/", include("apps.core.urls")),
    # Console de l'équipe Nodinno, séparée de l'application cliente (spécifications 14.2).
    path("api/v1/platform/", include("apps.core.platform_urls")),
    # Chaque module métier a son préfixe (spécifications 6.5).
    path("api/v1/demo/", include("apps.demo.urls")),
    path("api/v1/socle/", include("apps.socle.urls")),
    path("api/v1/pms/", include("apps.pms.urls")),
]

if settings.DEBUG:
    urlpatterns.append(path("api/v1/schema/", SpectacularAPIView.as_view()))
