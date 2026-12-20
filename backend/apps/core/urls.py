from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.HealthView.as_view(), name="health"),
    path("organisation", views.OrganisationView.as_view(), name="organisation"),
    path("legal-entities", views.LegalEntityListView.as_view(), name="legal-entity-list"),
    path(
        "legal-entities/<uuid:pk>",
        views.LegalEntityDetailView.as_view(),
        name="legal-entity-detail",
    ),
]
