from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

urlpatterns = [
    path("api/v1/", include("apps.core.urls")),
    # Chaque module métier a son préfixe (spécifications 6.5).
    path("api/v1/demo/", include("apps.demo.urls")),
]

if settings.DEBUG:
    urlpatterns.append(path("api/v1/schema/", SpectacularAPIView.as_view()))
