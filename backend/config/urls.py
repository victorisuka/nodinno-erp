from django.conf import settings
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

urlpatterns = [
    path("api/v1/", include("apps.core.urls")),
]

if settings.DEBUG:
    urlpatterns.append(path("api/v1/schema/", SpectacularAPIView.as_view()))
