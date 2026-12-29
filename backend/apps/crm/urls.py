"""Routes de la relation client (spécifications du CRM, 13.2)."""

from django.urls import path

from . import views

urlpatterns = [
    path(
        "profiles/<uuid:pk>/consents",
        views.CustomerConsentView.as_view(),
        name="crm-customer-consents",
    ),
    path(
        "profiles/<uuid:pk>/consents/questions",
        views.ConsentQuestionView.as_view(),
        name="crm-consent-questions",
    ),
    path(
        "profiles/<uuid:pk>/consents/withdraw",
        views.ConsentWithdrawView.as_view(),
        name="crm-consent-withdraw",
    ),
    path(
        "profiles/<uuid:pk>/consents/pass",
        views.ConsentPassView.as_view(),
        name="crm-consent-pass",
    ),
    path(
        "profiles/<uuid:pk>/consents/link",
        views.PreferenceLinkView.as_view(),
        name="crm-preference-link",
    ),
    path(
        "profiles/<uuid:pk>/consents/papers",
        views.ConsentPaperView.as_view(),
        name="crm-consent-papers",
    ),
    path("consents", views.JournalView.as_view(), name="crm-consent-journal"),
    path("consents/import", views.ConsentImportView.as_view(), name="crm-consent-import"),
    path("consents/<uuid:pk>/paper", views.JournalPaperView.as_view(), name="crm-consent-paper"),
    path("suppressions", views.SuppressionView.as_view(), name="crm-suppressions"),
    path("consent-texts", views.ConsentTextListView.as_view(), name="crm-text-list"),
    path("consent-texts/<uuid:pk>", views.ConsentTextView.as_view(), name="crm-text"),
    path(
        "consent-texts/<uuid:pk>/publish",
        views.ConsentTextPublishView.as_view(),
        name="crm-text-publish",
    ),
    path(
        "consent-texts/<uuid:pk>/withdraw",
        views.ConsentTextWithdrawView.as_view(),
        name="crm-text-withdraw",
    ),
    path(
        "public/preferences/<str:token>",
        views.PublicPreferencesView.as_view(),
        name="crm-public-preferences",
    ),
]
