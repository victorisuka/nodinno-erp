"""Routes de la relation client (spécifications du CRM, 13.2)."""

from django.urls import path

from . import knowledge_views, profile_views, views

urlpatterns = [
    path("profiles", profile_views.ProfileListView.as_view(), name="crm-profile-list"),
    path("profiles/<uuid:pk>", profile_views.ProfileView.as_view(), name="crm-profile"),
    path(
        "profiles/<uuid:pk>/summary",
        profile_views.ProfileSummaryView.as_view(),
        name="crm-profile-summary",
    ),
    path(
        "profiles/<uuid:pk>/timeline",
        profile_views.ProfileTimelineView.as_view(),
        name="crm-profile-timeline",
    ),
    path(
        "profiles/<uuid:pk>/amounts",
        profile_views.ProfileAmountsView.as_view(),
        name="crm-profile-amounts",
    ),
    path(
        "history/rebuild",
        profile_views.HistoryRebuildView.as_view(),
        name="crm-history-rebuild",
    ),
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
    path(
        "preference-types",
        knowledge_views.PreferenceTypeListView.as_view(),
        name="crm-preference-type-list",
    ),
    path(
        "preference-types/<str:code>/review",
        knowledge_views.PreferenceTypeReviewView.as_view(),
        name="crm-preference-type-review",
    ),
    path(
        "profiles/<uuid:pk>/preferences",
        knowledge_views.CustomerPreferenceView.as_view(),
        name="crm-customer-preferences",
    ),
    path(
        "profiles/<uuid:pk>/birthday",
        knowledge_views.BirthdayView.as_view(),
        name="crm-customer-birthday",
    ),
    path(
        "profiles/<uuid:pk>/notes",
        knowledge_views.CustomerNoteListView.as_view(),
        name="crm-customer-notes",
    ),
    path("preferences/<uuid:pk>", knowledge_views.PreferenceView.as_view(), name="crm-preference"),
    path(
        "preferences/<uuid:pk>/confirm",
        knowledge_views.PreferenceConfirmView.as_view(),
        name="crm-preference-confirm",
    ),
    path("notes/<uuid:pk>", knowledge_views.NoteView.as_view(), name="crm-note"),
    path(
        "notes/<uuid:pk>/replace",
        knowledge_views.NoteReplaceView.as_view(),
        name="crm-note-replace",
    ),
    path("notes/<uuid:pk>/hide", knowledge_views.NoteHideView.as_view(), name="crm-note-hide"),
    path(
        "data-requests", knowledge_views.DataRequestListView.as_view(), name="crm-data-request-list"
    ),
    path(
        "data-requests/<uuid:pk>/file",
        knowledge_views.DataRequestFileView.as_view(),
        name="crm-data-request-file",
    ),
    path(
        "data-requests/<uuid:pk>/close",
        knowledge_views.DataRequestCloseView.as_view(),
        name="crm-data-request-close",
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
