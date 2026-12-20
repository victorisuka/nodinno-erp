from django.urls import path

from . import platform_views as console

urlpatterns = [
    path("organisations", console.OrganisationListView.as_view(), name="platform-organisations"),
    path(
        "organisations/<uuid:pk>",
        console.OrganisationDetailView.as_view(),
        name="platform-organisation",
    ),
    path(
        "organisations/<uuid:pk>/suspend",
        console.SuspendOrganisationView.as_view(),
        name="platform-organisation-suspend",
    ),
    path(
        "organisations/<uuid:pk>/reactivate",
        console.ReactivateOrganisationView.as_view(),
        name="platform-organisation-reactivate",
    ),
    path(
        "organisations/<uuid:pk>/terminate",
        console.TerminateOrganisationView.as_view(),
        name="platform-organisation-terminate",
    ),
    path(
        "organisations/<uuid:pk>/subscriptions",
        console.SubscriptionsView.as_view(),
        name="platform-subscriptions",
    ),
    path(
        "organisations/<uuid:pk>/support-access",
        console.SupportRequestView.as_view(),
        name="platform-support-request",
    ),
    path("modules", console.CatalogueModulesView.as_view(), name="platform-modules"),
    path("permissions", console.CataloguePermissionsView.as_view(), name="platform-permissions"),
    path("staff", console.StaffListView.as_view(), name="platform-staff"),
    path("staff/<uuid:pk>", console.StaffDetailView.as_view(), name="platform-staff-detail"),
    path(
        "users/<uuid:pk>/disable", console.DisableUserView.as_view(), name="platform-user-disable"
    ),
    path("settings", console.PlatformSettingsView.as_view(), name="platform-settings"),
    path("audit-logs", console.PlatformAuditView.as_view(), name="platform-audit"),
    path("health", console.PlatformHealthView.as_view(), name="platform-health"),
]
