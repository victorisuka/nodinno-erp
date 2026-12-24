from django.urls import path

from . import closure_views as closure
from . import confirmation_views as confirmation
from . import folio_views as folio
from . import group_views as group
from . import guest_views as guest
from . import housekeeping_views as hk
from . import partner_views as partner
from . import registration_views as registration
from . import reservation_views as booking
from . import tariff_views as tariffs
from . import views

urlpatterns = [
    path("amenities", views.AmenityListView.as_view(), name="pms-amenity-list"),
    path("room-types", views.RoomTypeListView.as_view(), name="pms-room-type-list"),
    path("room-types/<uuid:pk>", views.RoomTypeDetailView.as_view(), name="pms-room-type"),
    path(
        "room-types/<uuid:pk>/archive",
        views.ArchiveRoomTypeView.as_view(),
        name="pms-room-type-archive",
    ),
    path(
        "room-types/<uuid:pk>/reactivate",
        views.ReactivateRoomTypeView.as_view(),
        name="pms-room-type-reactivate",
    ),
    path("rooms", views.RoomListView.as_view(), name="pms-room-list"),
    path("rooms/<uuid:pk>", views.RoomDetailView.as_view(), name="pms-room"),
    path("rooms/<uuid:pk>/archive", views.ArchiveRoomView.as_view(), name="pms-room-archive"),
    path(
        "rooms/<uuid:pk>/reactivate", views.ReactivateRoomView.as_view(), name="pms-room-reactivate"
    ),
    path(
        "rooms/<uuid:pk>/change-type",
        views.ChangeRoomTypeView.as_view(),
        name="pms-room-change-type",
    ),
    path("rooms/<uuid:pk>/connect", views.ConnectRoomView.as_view(), name="pms-room-connect"),
    path(
        "rooms/<uuid:pk>/disconnect", views.DisconnectRoomView.as_view(), name="pms-room-disconnect"
    ),
    path("rooms/<uuid:pk>/blocks", views.BlockRoomView.as_view(), name="pms-room-block"),
    path("blocks/<uuid:pk>", views.BlockPeriodView.as_view(), name="pms-block"),
    path("blocks/<uuid:pk>/release", views.ReleaseBlockView.as_view(), name="pms-block-release"),
    path("sources", tariffs.SourceListView.as_view(), name="pms-source-list"),
    path("sources/<uuid:pk>", tariffs.SourceDetailView.as_view(), name="pms-source"),
    path("rate-plans", tariffs.RatePlanListView.as_view(), name="pms-rate-plan-list"),
    path("rate-plans/<uuid:pk>", tariffs.RatePlanDetailView.as_view(), name="pms-rate-plan"),
    path(
        "rate-plans/<uuid:pk>/archive",
        tariffs.ArchivePlanView.as_view(),
        name="pms-rate-plan-archive",
    ),
    path(
        "rate-plans/<uuid:pk>/reactivate",
        tariffs.ReactivatePlanView.as_view(),
        name="pms-rate-plan-reactivate",
    ),
    path("seasons", tariffs.SeasonListView.as_view(), name="pms-season-list"),
    path("seasons/<uuid:pk>", tariffs.SeasonDetailView.as_view(), name="pms-season"),
    path("rates", tariffs.RateListView.as_view(), name="pms-rate-list"),
    path("rates/<uuid:pk>/close", tariffs.CloseRateView.as_view(), name="pms-rate-close"),
    path("supplements", tariffs.SupplementListView.as_view(), name="pms-supplement-list"),
    path("restrictions", tariffs.RestrictionListView.as_view(), name="pms-restriction-list"),
    path("restrictions/<uuid:pk>", tariffs.RestrictionDetailView.as_view(), name="pms-restriction"),
    path("prices/quote", tariffs.QuoteView.as_view(), name="pms-price-quote"),
    path("availability", booking.AvailabilityView.as_view(), name="pms-availability"),
    path("free-rooms", booking.FreeRoomsView.as_view(), name="pms-free-rooms"),
    path("reservations", booking.ReservationListView.as_view(), name="pms-reservation-list"),
    path("reservations/<uuid:pk>", booking.ReservationDetailView.as_view(), name="pms-reservation"),
    path(
        "reservations/<uuid:pk>/preview",
        booking.ReservationPreviewView.as_view(),
        name="pms-reservation-preview",
    ),
    path(
        "reservations/<uuid:pk>/confirm",
        booking.ConfirmView.as_view(),
        name="pms-reservation-confirm",
    ),
    path(
        "reservations/<uuid:pk>/assign-room",
        booking.AssignRoomView.as_view(),
        name="pms-reservation-assign",
    ),
    path(
        "reservations/<uuid:pk>/cancel", booking.CancelView.as_view(), name="pms-reservation-cancel"
    ),
    path(
        "reservations/<uuid:pk>/no-show",
        booking.NoShowView.as_view(),
        name="pms-reservation-no-show",
    ),
    path("planning", booking.PlanningView.as_view(), name="pms-planning"),
    path("reservations/<uuid:pk>/move", booking.MoveView.as_view(), name="pms-reservation-move"),
    path("today", booking.DayListsView.as_view(), name="pms-today"),
    path("reservations/<uuid:pk>/check-in", booking.CheckInView.as_view(), name="pms-check-in"),
    path(
        "reservations/<uuid:pk>/change-room",
        booking.ChangeRoomView.as_view(),
        name="pms-change-room",
    ),
    path(
        "reservations/<uuid:pk>/change-departure",
        booking.ChangeDepartureView.as_view(),
        name="pms-change-departure",
    ),
    path("reservations/<uuid:pk>/check-out", booking.CheckOutView.as_view(), name="pms-check-out"),
    path("reservations/<uuid:pk>/folios", folio.FolioListView.as_view(), name="pms-folio-list"),
    path("reservations/<uuid:pk>/charges", folio.PostServiceView.as_view(), name="pms-charge-post"),
    path(
        "reservations/<uuid:pk>/supplements",
        folio.PostSupplementView.as_view(),
        name="pms-supplement-post",
    ),
    path(
        "reservations/<uuid:pk>/post-nights", folio.PostNightsView.as_view(), name="pms-post-nights"
    ),
    path(
        "reservations/<uuid:pk>/room-charges",
        folio.RoomChargesView.as_view(),
        name="pms-room-charges",
    ),
    path("folios/<uuid:pk>/routes", folio.FolioRoutesView.as_view(), name="pms-folio-routes"),
    path("folios/<uuid:pk>/invoice", folio.InvoiceFolioView.as_view(), name="pms-folio-invoice"),
    path("charges/<uuid:pk>/correct", folio.CorrectChargeView.as_view(), name="pms-charge-correct"),
    path(
        "charges/<uuid:pk>/transfer", folio.TransferChargeView.as_view(), name="pms-charge-transfer"
    ),
    path("housekeeping/board", hk.BoardView.as_view(), name="pms-hk-board"),
    path("housekeeping/plan", hk.PlanView.as_view(), name="pms-hk-plan"),
    path("housekeeping/staff", hk.StaffView.as_view(), name="pms-hk-staff"),
    path("housekeeping/propose", hk.ProposeView.as_view(), name="pms-hk-propose"),
    path("housekeeping/my-tasks", hk.MyTasksView.as_view(), name="pms-hk-my-tasks"),
    path("housekeeping/tasks/<uuid:pk>/assign", hk.AssignTaskView.as_view(), name="pms-hk-assign"),
    path("housekeeping/tasks/<uuid:pk>/start", hk.StartTaskView.as_view(), name="pms-hk-start"),
    path("housekeeping/tasks/<uuid:pk>/finish", hk.FinishTaskView.as_view(), name="pms-hk-finish"),
    path("rooms/<uuid:pk>/inspect", hk.InspectRoomView.as_view(), name="pms-room-inspect"),
    path(
        "rooms/<uuid:pk>/cleanliness",
        hk.RoomCleanlinessView.as_view(),
        name="pms-room-cleanliness",
    ),
    path("rooms/<uuid:pk>/service", hk.RoomServiceView.as_view(), name="pms-room-service"),
    path("rooms/<uuid:pk>/issues", hk.ReportIssueView.as_view(), name="pms-room-issue"),
    path("issues", hk.IssueListView.as_view(), name="pms-issue-list"),
    path("issues/<uuid:pk>/resolve", hk.ResolveIssueView.as_view(), name="pms-issue-resolve"),
    path("closure/check", closure.ClosureCheckView.as_view(), name="pms-closure-check"),
    path("closures", closure.ClosureListView.as_view(), name="pms-closure-list"),
    path("reports/period", closure.PeriodReportView.as_view(), name="pms-report-period"),
    path("reports/export", closure.ReportExportView.as_view(), name="pms-report-export"),
    path("reports/balances", closure.BalancesReportView.as_view(), name="pms-report-balances"),
    path("reports/no-shows", closure.NoShowReportView.as_view(), name="pms-report-no-shows"),
    path("agencies", partner.AgencyListView.as_view(), name="pms-agency-list"),
    path("commissions", partner.CommissionListView.as_view(), name="pms-commission-list"),
    path(
        "commissions/settle", partner.SettleCommissionsView.as_view(), name="pms-commission-settle"
    ),
    path(
        "commissions/<uuid:pk>/cancel",
        partner.CancelCommissionView.as_view(),
        name="pms-commission-cancel",
    ),
    path("company-accounts", partner.CompanyAccountsView.as_view(), name="pms-company-accounts"),
    path("reports/sources", partner.SourceReportView.as_view(), name="pms-report-sources"),
    path("groups", group.GroupListView.as_view(), name="pms-group-list"),
    path("groups/<uuid:pk>", group.GroupDetailView.as_view(), name="pms-group"),
    path("groups/<uuid:pk>/rooms", group.GroupAddRoomsView.as_view(), name="pms-group-add-rooms"),
    path("groups/<uuid:pk>/attach", group.GroupAttachView.as_view(), name="pms-group-attach"),
    path("groups/<uuid:pk>/detach", group.GroupDetachView.as_view(), name="pms-group-detach"),
    path("groups/<uuid:pk>/rooming", group.GroupRoomingView.as_view(), name="pms-group-rooming"),
    path(
        "groups/<uuid:pk>/cancel-rooms",
        group.GroupCancelRoomsView.as_view(),
        name="pms-group-cancel-rooms",
    ),
    path("groups/<uuid:pk>/check-in", group.GroupCheckInView.as_view(), name="pms-group-check-in"),
    path(
        "groups/<uuid:pk>/confirmations",
        confirmation.GroupConfirmationListView.as_view(),
        name="pms-group-confirmation-list",
    ),
    path("waitlist", group.WaitlistView.as_view(), name="pms-waitlist"),
    path(
        "waitlist/<uuid:pk>/convert",
        group.WaitlistConvertView.as_view(),
        name="pms-waitlist-convert",
    ),
    path(
        "waitlist/<uuid:pk>/withdraw",
        group.WaitlistWithdrawView.as_view(),
        name="pms-waitlist-withdraw",
    ),
    path(
        "customers/<uuid:pk>/health-notes",
        guest.CustomerHealthView.as_view(),
        name="pms-customer-health",
    ),
    path(
        "reservations/<uuid:pk>/health-notes",
        guest.ReservationHealthView.as_view(),
        name="pms-reservation-health",
    ),
    path("health-notes/<uuid:pk>", guest.HealthNoteView.as_view(), name="pms-health-note"),
    path(
        "health-notes/<uuid:pk>/reveal",
        guest.RevealHealthView.as_view(),
        name="pms-health-reveal",
    ),
    path("watchlist", guest.WatchlistView.as_view(), name="pms-watchlist"),
    path("watchlist/<uuid:pk>/lift", guest.WatchLiftView.as_view(), name="pms-watch-lift"),
    path(
        "reservations/<uuid:pk>/watchlist",
        guest.ReservationWatchView.as_view(),
        name="pms-reservation-watch",
    ),
    path("lost-items", guest.LostItemListView.as_view(), name="pms-lost-item-list"),
    path(
        "lost-items/<uuid:pk>/return",
        guest.LostItemReturnView.as_view(),
        name="pms-lost-item-return",
    ),
    path(
        "lost-items/<uuid:pk>/discard",
        guest.LostItemDiscardView.as_view(),
        name="pms-lost-item-discard",
    ),
    path(
        "reservations/<uuid:pk>/pre-registration",
        guest.SendPreRegistrationView.as_view(),
        name="pms-pre-registration-send",
    ),
    path(
        "pre-registrations/<uuid:pk>",
        guest.ReviewPreRegistrationView.as_view(),
        name="pms-pre-registration",
    ),
    path(
        "pre-registrations/<uuid:pk>/approve",
        guest.ApprovePreRegistrationView.as_view(),
        name="pms-pre-registration-approve",
    ),
    path(
        "pre-registrations/<uuid:pk>/reject",
        guest.RejectPreRegistrationView.as_view(),
        name="pms-pre-registration-reject",
    ),
    path(
        "public/pre-registration/<str:token>",
        guest.PublicPreRegistrationView.as_view(),
        name="pms-public-pre-registration",
    ),
    path(
        "reservations/<uuid:pk>/registration-card",
        registration.RegistrationCardView.as_view(),
        name="pms-registration-card",
    ),
    path(
        "reservations/<uuid:pk>/confirmations",
        confirmation.ConfirmationListView.as_view(),
        name="pms-confirmation-list",
    ),
    path(
        "confirmations/<uuid:pk>/pdf",
        confirmation.ConfirmationPdfView.as_view(),
        name="pms-confirmation-pdf",
    ),
    path(
        "confirmations/<uuid:pk>/retry",
        confirmation.ConfirmationRetryView.as_view(),
        name="pms-confirmation-retry",
    ),
]
