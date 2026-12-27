from django.urls import path

from . import account_views, lodging_views, quote_views, sheet_views, tab_views, views

urlpatterns = [
    path("spaces", views.SpaceListView.as_view(), name="events-space-list"),
    path("spaces/<uuid:pk>", views.SpaceView.as_view(), name="events-space"),
    path("spaces/<uuid:pk>/status", views.SpaceStatusView.as_view(), name="events-space-status"),
    path("spaces/<uuid:pk>/plan", views.SpacePlanView.as_view(), name="events-space-plan"),
    path("spaces/<uuid:pk>/photos", views.SpacePhotosView.as_view(), name="events-space-photos"),
    path("photos/<uuid:pk>", views.SpacePhotoView.as_view(), name="events-photo"),
    path("resources", views.ResourceListView.as_view(), name="events-resource-list"),
    path("resources/<uuid:pk>", views.ResourceView.as_view(), name="events-resource"),
    path("calendar", views.CalendarView.as_view(), name="events-calendar"),
    path("availability", views.AvailabilityView.as_view(), name="events-availability"),
    path("options", views.OptionsView.as_view(), name="events-options"),
    path("blocks", views.BlockListView.as_view(), name="events-block-list"),
    path("blocks/<uuid:pk>", views.BlockView.as_view(), name="events-block"),
    path("bookings", views.BookingListView.as_view(), name="events-booking-list"),
    path("bookings/<uuid:pk>", views.BookingView.as_view(), name="events-booking"),
    path(
        "bookings/<uuid:pk>/option", views.BookingOptionView.as_view(), name="events-booking-option"
    ),
    path("bookings/<uuid:pk>/lose", views.BookingLoseView.as_view(), name="events-booking-lose"),
    path(
        "bookings/<uuid:pk>/reopen", views.BookingReopenView.as_view(), name="events-booking-reopen"
    ),
    path("bookings/<uuid:pk>/slots", views.BookingSlotsView.as_view(), name="events-booking-slots"),
    path(
        "bookings/<uuid:pk>/slots/<uuid:slot_id>",
        views.BookingSlotView.as_view(),
        name="events-booking-slot",
    ),
    path("due", account_views.DueView.as_view(), name="events-due"),
    path(
        "bookings/<uuid:pk>/confirm",
        account_views.BookingConfirmView.as_view(),
        name="events-booking-confirm",
    ),
    path(
        "bookings/<uuid:pk>/cancel",
        account_views.BookingCancelView.as_view(),
        name="events-booking-cancel",
    ),
    path(
        "bookings/<uuid:pk>/guaranteed",
        account_views.BookingGuaranteeView.as_view(),
        name="events-booking-guaranteed",
    ),
    path(
        "bookings/<uuid:pk>/account",
        account_views.BookingAccountView.as_view(),
        name="events-booking-account",
    ),
    path(
        "bookings/<uuid:pk>/finish",
        account_views.BookingFinishView.as_view(),
        name="events-booking-finish",
    ),
    path(
        "bookings/<uuid:pk>/charges",
        account_views.BookingChargesView.as_view(),
        name="events-booking-charges",
    ),
    path(
        "bookings/<uuid:pk>/charges/<uuid:supplement_id>",
        account_views.BookingChargeView.as_view(),
        name="events-booking-charge",
    ),
    path(
        "bookings/<uuid:pk>/invoice",
        account_views.BookingInvoiceView.as_view(),
        name="events-booking-invoice",
    ),
    path(
        "instalments/<uuid:pk>/remind",
        account_views.DepositRemindView.as_view(),
        name="events-instalment-remind",
    ),
    path("bookings/<uuid:pk>/lodging", lodging_views.LodgingView.as_view(), name="events-lodging"),
    path(
        "bookings/<uuid:pk>/lodging/ask",
        lodging_views.LodgingAskView.as_view(),
        name="events-lodging-ask",
    ),
    path(
        "bookings/<uuid:pk>/lodging/release",
        lodging_views.LodgingReleaseView.as_view(),
        name="events-lodging-release",
    ),
    path("bookings/<uuid:pk>/tab", tab_views.TabView.as_view(), name="events-tab"),
    path("tab-menu", tab_views.TabMenuView.as_view(), name="events-tab-menu"),
    path("bookings/<uuid:pk>/review", tab_views.ReviewView.as_view(), name="events-review"),
    path("reports", tab_views.EventReportView.as_view(), name="events-report"),
    path("reports/export", tab_views.EventReportExportView.as_view(), name="events-report-export"),
    path("teams", sheet_views.TeamsView.as_view(), name="events-team-list"),
    path("sheets", sheet_views.SheetListView.as_view(), name="events-sheet-list"),
    path("bookings/<uuid:pk>/sheet", sheet_views.SheetView.as_view(), name="events-sheet"),
    path(
        "bookings/<uuid:pk>/sheet/publish",
        sheet_views.SheetPublishView.as_view(),
        name="events-sheet-publish",
    ),
    path(
        "bookings/<uuid:pk>/sheet/acknowledge",
        sheet_views.SheetAcknowledgeView.as_view(),
        name="events-sheet-acknowledge",
    ),
    path(
        "bookings/<uuid:pk>/sheet/steps",
        sheet_views.SheetStepView.as_view(),
        name="events-sheet-step",
    ),
    path(
        "bookings/<uuid:pk>/sheet/pdf", sheet_views.SheetPdfView.as_view(), name="events-sheet-pdf"
    ),
    path(
        "bookings/<uuid:pk>/sheet/plans/<uuid:space_id>",
        sheet_views.SheetPlanView.as_view(),
        name="events-sheet-plan",
    ),
    path("today", sheet_views.TodayView.as_view(), name="events-today"),
    path("bookings/<uuid:pk>/start", sheet_views.StartView.as_view(), name="events-booking-start"),
    path(
        "bookings/<uuid:pk>/extend", sheet_views.ExtendView.as_view(), name="events-booking-extend"
    ),
    path(
        "bookings/<uuid:pk>/consumptions",
        sheet_views.ConsumeView.as_view(),
        name="events-booking-consume",
    ),
    path("bookings/<uuid:pk>/end", sheet_views.EndView.as_view(), name="events-booking-end"),
    path("offers", quote_views.OffersView.as_view(), name="events-offers"),
    path("services", quote_views.ServiceListView.as_view(), name="events-service-list"),
    path("services/<uuid:pk>", quote_views.ServiceView.as_view(), name="events-service"),
    path(
        "services/<uuid:pk>/archive",
        quote_views.ServiceArchiveView.as_view(),
        name="events-service-archive",
    ),
    path("packages", quote_views.PackageListView.as_view(), name="events-package-list"),
    path("packages/<uuid:pk>", quote_views.PackageView.as_view(), name="events-package"),
    path(
        "packages/<uuid:pk>/archive",
        quote_views.PackageArchiveView.as_view(),
        name="events-package-archive",
    ),
    path("terms", quote_views.TermsListView.as_view(), name="events-terms-list"),
    path("terms/<uuid:pk>", quote_views.TermsView.as_view(), name="events-terms"),
    path(
        "terms/<uuid:pk>/archive",
        quote_views.TermsArchiveView.as_view(),
        name="events-terms-archive",
    ),
    path(
        "bookings/<uuid:pk>/quotes",
        quote_views.BookingQuotesView.as_view(),
        name="events-booking-quotes",
    ),
    path(
        "bookings/<uuid:pk>/room-prices",
        quote_views.RoomPricesView.as_view(),
        name="events-booking-room-prices",
    ),
    path("quotes/<uuid:pk>", quote_views.QuoteView.as_view(), name="events-quote"),
    path("quotes/<uuid:pk>/send", quote_views.QuoteSendView.as_view(), name="events-quote-send"),
    path(
        "quotes/<uuid:pk>/accept", quote_views.QuoteAcceptView.as_view(), name="events-quote-accept"
    ),
    path(
        "quotes/<uuid:pk>/refuse", quote_views.QuoteRefuseView.as_view(), name="events-quote-refuse"
    ),
    path(
        "quotes/<uuid:pk>/revise", quote_views.QuoteReviseView.as_view(), name="events-quote-revise"
    ),
    path(
        "quotes/<uuid:pk>/approval",
        quote_views.QuoteApprovalView.as_view(),
        name="events-quote-approval",
    ),
    path(
        "quotes/<uuid:pk>/document",
        quote_views.QuoteDocumentView.as_view(),
        name="events-quote-document",
    ),
    path(
        "quotes/<uuid:pk>/contract",
        quote_views.QuoteContractView.as_view(),
        name="events-quote-contract",
    ),
    path(
        "quotes/<uuid:pk>/agreement",
        quote_views.QuoteAgreementView.as_view(),
        name="events-quote-agreement",
    ),
]
