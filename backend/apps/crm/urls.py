"""Routes de la relation client (spécifications du CRM, 13.2)."""

from django.urls import path

from . import (
    automation_views,
    campaign_views,
    complaint_views,
    knowledge_views,
    profile_views,
    review_views,
    segment_views,
    views,
)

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
    path("dashboard", complaint_views.DashboardView.as_view(), name="crm-dashboard"),
    path("complaints", complaint_views.ComplaintListView.as_view(), name="crm-complaint-list"),
    path(
        "complaints/options",
        complaint_views.ComplaintOptionsView.as_view(),
        name="crm-complaint-options",
    ),
    path("complaints/<uuid:pk>", complaint_views.ComplaintView.as_view(), name="crm-complaint"),
    path(
        "complaints/<uuid:pk>/assign",
        complaint_views.ComplaintAssignView.as_view(),
        name="crm-complaint-assign",
    ),
    path(
        "complaints/<uuid:pk>/actions",
        complaint_views.ComplaintActionView.as_view(),
        name="crm-complaint-action",
    ),
    path(
        "complaints/<uuid:pk>/reply",
        complaint_views.ComplaintReplyView.as_view(),
        name="crm-complaint-reply",
    ),
    path(
        "complaints/<uuid:pk>/resolve",
        complaint_views.ComplaintResolveView.as_view(),
        name="crm-complaint-resolve",
    ),
    path(
        "complaints/<uuid:pk>/escalate",
        complaint_views.ComplaintEscalateView.as_view(),
        name="crm-complaint-escalate",
    ),
    path(
        "complaints/<uuid:pk>/reopen",
        complaint_views.ComplaintReopenView.as_view(),
        name="crm-complaint-reopen",
    ),
    path(
        "complaints/<uuid:pk>/close",
        complaint_views.ComplaintCloseView.as_view(),
        name="crm-complaint-close",
    ),
    path(
        "complaints/<uuid:pk>/maintenance",
        complaint_views.ComplaintRepairView.as_view(),
        name="crm-complaint-repair",
    ),
    path(
        "complaints/<uuid:pk>/gestures",
        complaint_views.ComplaintGestureView.as_view(),
        name="crm-complaint-gesture",
    ),
    path(
        "complaints/<uuid:pk>/photos",
        complaint_views.ComplaintPhotoListView.as_view(),
        name="crm-complaint-photos",
    ),
    path(
        "gestures/<uuid:pk>/done",
        complaint_views.GestureDoneView.as_view(),
        name="crm-gesture-done",
    ),
    path(
        "gestures/<uuid:pk>/drop",
        complaint_views.GestureDropView.as_view(),
        name="crm-gesture-drop",
    ),
    path(
        "complaint-photos/<uuid:pk>",
        complaint_views.ComplaintPhotoView.as_view(),
        name="crm-complaint-photo",
    ),
    path("segments", segment_views.SegmentListView.as_view(), name="crm-segment-list"),
    path(
        "segments/options", segment_views.SegmentOptionsView.as_view(), name="crm-segment-options"
    ),
    path(
        "segments/preview", segment_views.SegmentPreviewView.as_view(), name="crm-segment-preview"
    ),
    path("segments/<uuid:pk>", segment_views.SegmentView.as_view(), name="crm-segment"),
    path(
        "segments/<uuid:pk>/activate",
        segment_views.SegmentActivateView.as_view(),
        name="crm-segment-activate",
    ),
    path(
        "segments/<uuid:pk>/refresh",
        segment_views.SegmentRefreshView.as_view(),
        name="crm-segment-refresh",
    ),
    path(
        "segments/<uuid:pk>/archive",
        segment_views.SegmentArchiveView.as_view(),
        name="crm-segment-archive",
    ),
    path(
        "segments/<uuid:pk>/freeze",
        segment_views.SegmentFreezeView.as_view(),
        name="crm-segment-freeze",
    ),
    path(
        "segments/<uuid:pk>/export",
        segment_views.SegmentExportView.as_view(),
        name="crm-segment-export",
    ),
    path(
        "segments/<uuid:pk>/members",
        segment_views.SegmentMemberListView.as_view(),
        name="crm-segment-members",
    ),
    path(
        "segments/<uuid:pk>/members/<uuid:customer_id>",
        segment_views.SegmentReasonView.as_view(),
        name="crm-segment-reason",
    ),
    path(
        "profiles/<uuid:pk>/segments",
        segment_views.CustomerSegmentView.as_view(),
        name="crm-customer-segments",
    ),
    path("mail-templates", campaign_views.MailTemplateListView.as_view(), name="crm-template-list"),
    path(
        "mail-templates/<uuid:pk>", campaign_views.MailTemplateView.as_view(), name="crm-template"
    ),
    path(
        "mail-templates/<uuid:pk>/publish",
        campaign_views.MailTemplatePublishView.as_view(),
        name="crm-template-publish",
    ),
    path(
        "mail-templates/<uuid:pk>/archive",
        campaign_views.MailTemplateArchiveView.as_view(),
        name="crm-template-archive",
    ),
    path("mail-images", campaign_views.MailImageListView.as_view(), name="crm-mail-images"),
    path("mail-images/<uuid:pk>", campaign_views.MailImageView.as_view(), name="crm-mail-image"),
    path("mail-preview", campaign_views.MailPreviewView.as_view(), name="crm-mail-preview"),
    path("mail-sender", campaign_views.MailSenderView.as_view(), name="crm-mail-sender"),
    path(
        "mail-sender/verify",
        campaign_views.MailSenderVerifyView.as_view(),
        name="crm-mail-sender-verify",
    ),
    path("campaigns", campaign_views.CampaignListView.as_view(), name="crm-campaign-list"),
    path(
        "campaigns/options",
        campaign_views.CampaignOptionsView.as_view(),
        name="crm-campaign-options",
    ),
    path("campaigns/offer", campaign_views.CampaignOfferView.as_view(), name="crm-campaign-offer"),
    path("campaigns/<uuid:pk>", campaign_views.CampaignView.as_view(), name="crm-campaign"),
    path(
        "campaigns/<uuid:pk>/audience",
        campaign_views.CampaignAudienceView.as_view(),
        name="crm-campaign-audience",
    ),
    path(
        "campaigns/<uuid:pk>/submit",
        campaign_views.CampaignSubmitView.as_view(),
        name="crm-campaign-submit",
    ),
    path(
        "campaigns/<uuid:pk>/reopen",
        campaign_views.CampaignReopenView.as_view(),
        name="crm-campaign-reopen",
    ),
    path(
        "campaigns/<uuid:pk>/pause",
        campaign_views.CampaignPauseView.as_view(),
        name="crm-campaign-pause",
    ),
    path(
        "campaigns/<uuid:pk>/resume",
        campaign_views.CampaignResumeView.as_view(),
        name="crm-campaign-resume",
    ),
    path(
        "campaigns/<uuid:pk>/stop",
        campaign_views.CampaignStopView.as_view(),
        name="crm-campaign-stop",
    ),
    path(
        "campaigns/<uuid:pk>/copy",
        campaign_views.CampaignCopyView.as_view(),
        name="crm-campaign-copy",
    ),
    path(
        "campaigns/<uuid:pk>/test",
        campaign_views.CampaignTestView.as_view(),
        name="crm-campaign-test",
    ),
    path(
        "campaigns/<uuid:pk>/report",
        campaign_views.CampaignReportView.as_view(),
        name="crm-campaign-report",
    ),
    path("automations", automation_views.AutomationListView.as_view(), name="crm-automation-list"),
    path("automations/<uuid:pk>", automation_views.AutomationView.as_view(), name="crm-automation"),
    path(
        "automations/<uuid:pk>/activate",
        automation_views.AutomationActivateView.as_view(),
        name="crm-automation-activate",
    ),
    path(
        "automations/<uuid:pk>/reopen",
        automation_views.AutomationReopenView.as_view(),
        name="crm-automation-reopen",
    ),
    path(
        "automations/<uuid:pk>/pause",
        automation_views.AutomationPauseView.as_view(),
        name="crm-automation-pause",
    ),
    path(
        "automations/<uuid:pk>/resume",
        automation_views.AutomationResumeView.as_view(),
        name="crm-automation-resume",
    ),
    path(
        "automations/<uuid:pk>/stop",
        automation_views.AutomationStopView.as_view(),
        name="crm-automation-stop",
    ),
    path(
        "automations/<uuid:pk>/copy",
        automation_views.AutomationCopyView.as_view(),
        name="crm-automation-copy",
    ),
    path(
        "automations/<uuid:pk>/test",
        automation_views.AutomationTestView.as_view(),
        name="crm-automation-test",
    ),
    path(
        "automations/<uuid:pk>/report",
        automation_views.AutomationReportView.as_view(),
        name="crm-automation-report",
    ),
    path("surveys", review_views.SurveyListView.as_view(), name="crm-survey-list"),
    path("surveys/<uuid:pk>", review_views.SurveyView.as_view(), name="crm-survey"),
    path(
        "surveys/<uuid:pk>/activate",
        review_views.SurveyActivateView.as_view(),
        name="crm-survey-activate",
    ),
    path(
        "surveys/<uuid:pk>/archive",
        review_views.SurveyArchiveView.as_view(),
        name="crm-survey-archive",
    ),
    path("surveys/<uuid:pk>/copy", review_views.SurveyCopyView.as_view(), name="crm-survey-copy"),
    path(
        "surveys/<uuid:pk>/poster",
        review_views.SurveyPosterView.as_view(),
        name="crm-survey-poster",
    ),
    path(
        "surveys/<uuid:pk>/results",
        review_views.SurveyResultsView.as_view(),
        name="crm-survey-results",
    ),
    path(
        "survey-responses", review_views.SurveyResponseListView.as_view(), name="crm-response-list"
    ),
    path(
        "survey-responses/<uuid:pk>/hide",
        review_views.SurveyResponseHideView.as_view(),
        name="crm-response-hide",
    ),
    path(
        "survey-responses/<uuid:pk>/complaint",
        review_views.SurveyResponseComplaintView.as_view(),
        name="crm-response-complaint",
    ),
    path("reviews", review_views.ReviewListView.as_view(), name="crm-review-list"),
    path("reviews/summary", review_views.ReviewSummaryView.as_view(), name="crm-review-summary"),
    path("reviews/import", review_views.ReviewImportView.as_view(), name="crm-review-import"),
    path(
        "reviews/<uuid:pk>/answer",
        review_views.ReviewAnswerView.as_view(),
        name="crm-review-answer",
    ),
    path("reviews/<uuid:pk>/hide", review_views.ReviewHideView.as_view(), name="crm-review-hide"),
    path(
        "reviews/<uuid:pk>/complaint",
        review_views.ReviewComplaintView.as_view(),
        name="crm-review-complaint",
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
    path(
        "public/surveys/<str:token>",
        review_views.PublicSurveyView.as_view(),
        name="crm-public-survey",
    ),
    path(
        "public/unsubscribe/<str:token>",
        campaign_views.PublicUnsubscribeView.as_view(),
        name="crm-public-unsubscribe",
    ),
    path(
        "public/clicks/<str:token>/<str:language>/<int:rank>",
        campaign_views.PublicClickView.as_view(),
        name="crm-public-click",
    ),
    path(
        "webhooks/messaging/<str:adapter>",
        campaign_views.MessagingWebhookView.as_view(),
        name="crm-webhook-messaging",
    ),
]
