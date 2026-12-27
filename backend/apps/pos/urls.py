"""Routes du point de vente ; les actions d'état ont leur propre route (12)."""

from django.urls import path

from . import (
    banquet_views,
    bill_views,
    discount_views,
    move_views,
    order_views,
    recipe_views,
    report_views,
    reservation_views,
    room_views,
    sync_views,
    views,
)


def element(prefix, name, resource):
    """Liste, fiche, archivage et réactivation d'un élément de configuration."""
    listing = getattr(views, f"{resource}ListView")
    detail = getattr(views, f"{resource}DetailView")
    status = getattr(views, f"{resource}StatusView")
    return [
        path(prefix, listing.as_view(), name=f"pos-{name}-list"),
        path(f"{prefix}/<uuid:pk>", detail.as_view(), name=f"pos-{name}"),
        path(
            f"{prefix}/<uuid:pk>/archive",
            status.as_view(archived=True),
            name=f"pos-{name}-archive",
        ),
        path(
            f"{prefix}/<uuid:pk>/reactivate",
            status.as_view(archived=False),
            name=f"pos-{name}-reactivate",
        ),
    ]


urlpatterns = [
    *element("stations", "station", "Station"),
    *element("outlets", "outlet", "Outlet"),
    *element("categories", "category", "Category"),
    *element("option-groups", "option-group", "OptionGroup"),
    *element("menu-items", "menu-item", "MenuItem"),
    path(
        "menu-items/<uuid:pk>/availability",
        views.AvailabilityView.as_view(),
        name="pos-availability",
    ),
    path("menu-items/<uuid:pk>/photo", views.MenuItemPhotoView.as_view(), name="pos-photo"),
    path("recipes", recipe_views.RecipeBookView.as_view(), name="pos-recipe-list"),
    path(
        "menu-items/<uuid:pk>/recipe",
        recipe_views.ItemRecipeView.as_view(),
        name="pos-item-recipe",
    ),
    path(
        "options/<uuid:pk>/recipe",
        recipe_views.OptionRecipeView.as_view(),
        name="pos-option-recipe",
    ),
    path(
        "outlets/<uuid:pk>/floor-plan", order_views.FloorPlanView.as_view(), name="pos-floor-plan"
    ),
    path("outlets/<uuid:pk>/service", order_views.ServiceView.as_view(), name="pos-service"),
    path("outlets/<uuid:pk>/sale-menu", order_views.SaleMenuView.as_view(), name="pos-sale-menu"),
    path("orders", order_views.OrderListView.as_view(), name="pos-order-list"),
    path("orders/<uuid:pk>", order_views.OrderDetailView.as_view(), name="pos-order"),
    path(
        "orders/<uuid:pk>/hand-over",
        reservation_views.OrderHandOverView.as_view(),
        name="pos-order-hand-over",
    ),
    path(
        "scheduled-orders",
        reservation_views.ScheduledOrdersView.as_view(),
        name="pos-scheduled-orders",
    ),
    path(
        "table-reservations",
        reservation_views.ReservationListView.as_view(),
        name="pos-reservation-list",
    ),
    path(
        "table-reservations/calendar",
        reservation_views.ReservationCalendarView.as_view(),
        name="pos-reservation-calendar",
    ),
    path(
        "table-reservations/setup",
        reservation_views.ReservationSetupView.as_view(),
        name="pos-reservation-setup",
    ),
    path(
        "table-reservations/<uuid:pk>",
        reservation_views.ReservationDetailView.as_view(),
        name="pos-reservation",
    ),
    path(
        "table-reservations/<uuid:pk>/seat",
        reservation_views.ReservationSeatView.as_view(),
        name="pos-reservation-seat",
    ),
    path(
        "table-reservations/<uuid:pk>/cancel",
        reservation_views.ReservationCancelView.as_view(),
        name="pos-reservation-cancel",
    ),
    path(
        "table-reservations/<uuid:pk>/no-show",
        reservation_views.ReservationNoShowView.as_view(),
        name="pos-reservation-no-show",
    ),
    path("orders/<uuid:pk>/cancel", order_views.OrderCancelView.as_view(), name="pos-order-cancel"),
    path(
        "orders/<uuid:pk>/transfer",
        report_views.OrderTransferView.as_view(),
        name="pos-order-transfer",
    ),
    path(
        "cash-sessions/<uuid:pk>/orders",
        report_views.SessionOrdersView.as_view(),
        name="pos-session-orders",
    ),
    path(
        "cash-sessions/<uuid:pk>/transfer",
        report_views.SessionTransferView.as_view(),
        name="pos-session-transfer",
    ),
    path("reports/days", report_views.DayReportView.as_view(), name="pos-report-days"),
    path("reports/days/pdf", report_views.DayReportPdfView.as_view(), name="pos-report-days-pdf"),
    path(
        "reports/days/export",
        report_views.DayReportExportView.as_view(),
        name="pos-report-days-export",
    ),
    path(
        "reports",
        report_views.ReportIndexView.as_view(),
        name="pos-report-index",
    ),
    path(
        "reports/sessions/<uuid:pk>",
        report_views.SessionReportView.as_view(),
        name="pos-report-session",
    ),
    path(
        "reports/sessions/<uuid:pk>/pdf",
        report_views.SessionReportPdfView.as_view(),
        name="pos-report-session-pdf",
    ),
    path(
        "reports/sessions/<uuid:pk>/export",
        report_views.SessionReportExportView.as_view(),
        name="pos-report-session-export",
    ),
    path("orders/<uuid:pk>/lines", order_views.OrderLineListView.as_view(), name="pos-line-list"),
    path("order-lines/<uuid:pk>", order_views.OrderLineDetailView.as_view(), name="pos-line"),
    path("orders/<uuid:pk>/send", order_views.OrderSendView.as_view(), name="pos-order-send"),
    path(
        "order-lines/<uuid:pk>/cancel",
        order_views.LineCancelView.as_view(),
        name="pos-line-cancel",
    ),
    path("orders/<uuid:pk>/menus", order_views.OrderMenusView.as_view(), name="pos-order-menus"),
    path("order-menus/<uuid:pk>", order_views.OrderMenuView.as_view(), name="pos-order-menu"),
    path(
        "order-lines/<uuid:pk>/discount",
        discount_views.LineDiscountView.as_view(),
        name="pos-line-discount",
    ),
    path(
        "order-lines/<uuid:pk>/offer", discount_views.LineOfferView.as_view(), name="pos-line-offer"
    ),
    path(
        "discounts/<uuid:pk>/withdraw",
        discount_views.DiscountWithdrawView.as_view(),
        name="pos-discount-withdraw",
    ),
    path(
        "bills/<uuid:pk>/discount",
        discount_views.BillDiscountView.as_view(),
        name="pos-bill-discount",
    ),
    path(
        "orders/<uuid:pk>/change-table",
        move_views.ChangeTableView.as_view(),
        name="pos-order-change-table",
    ),
    path(
        "orders/<uuid:pk>/move-lines",
        move_views.MoveLinesView.as_view(),
        name="pos-order-move-lines",
    ),
    path("orders/<uuid:pk>/merge", move_views.MergeView.as_view(), name="pos-order-merge"),
    path(
        "orders/<uuid:pk>/servers", move_views.OrderServersView.as_view(), name="pos-order-servers"
    ),
    path(
        "orders/<uuid:pk>/change-server",
        move_views.ChangeServerView.as_view(),
        name="pos-order-change-server",
    ),
    path("preparation-tickets", order_views.TicketListView.as_view(), name="pos-ticket-list"),
    path(
        "preparation-tickets/<uuid:pk>/start",
        order_views.TicketStartView.as_view(),
        name="pos-ticket-start",
    ),
    path(
        "preparation-tickets/<uuid:pk>/ready",
        order_views.TicketReadyView.as_view(),
        name="pos-ticket-ready",
    ),
    path(
        "preparation-tickets/<uuid:pk>/acknowledge",
        order_views.TicketAcknowledgeView.as_view(),
        name="pos-ticket-acknowledge",
    ),
    path(
        "preparation-tickets/<uuid:pk>/serve",
        order_views.TicketServeView.as_view(),
        name="pos-ticket-serve",
    ),
    path(
        "preparation-stations",
        order_views.PreparationStationsView.as_view(),
        name="pos-preparation-stations",
    ),
    path("orders/<uuid:pk>/bills", bill_views.OrderBillsView.as_view(), name="pos-order-bills"),
    path("bills", bill_views.BillListView.as_view(), name="pos-bill-list"),
    path("bills/<uuid:pk>", bill_views.BillDetailView.as_view(), name="pos-bill"),
    path(
        "bills/<uuid:pk>/collection",
        bill_views.BillCollectionView.as_view(),
        name="pos-bill-collection",
    ),
    path("bills/<uuid:pk>/settle", bill_views.BillSettleView.as_view(), name="pos-bill-settle"),
    path("bills/<uuid:pk>/refund", bill_views.BillRefundView.as_view(), name="pos-bill-refund"),
    path(
        "bills/<uuid:pk>/reissue-invoice",
        bill_views.BillReissueView.as_view(),
        name="pos-bill-reissue",
    ),
    path("bills/<uuid:pk>/note", bill_views.BillNoteView.as_view(), name="pos-bill-note"),
    path("bills/<uuid:pk>/ticket", bill_views.BillTicketView.as_view(), name="pos-bill-ticket"),
    path("bills/<uuid:pk>/send", bill_views.BillSendView.as_view(), name="pos-bill-send"),
    path("stays", room_views.StaysView.as_view(), name="pos-stay-list"),
    path(
        "bills/<uuid:pk>/charge-to-room",
        room_views.ChargeToRoomView.as_view(),
        name="pos-bill-charge-to-room",
    ),
    path(
        "bills/<uuid:pk>/reverse-room-charge",
        room_views.ReverseRoomChargeView.as_view(),
        name="pos-bill-reverse-room-charge",
    ),
    path(
        "orders/<uuid:pk>/inclusions",
        room_views.OrderInclusionsView.as_view(),
        name="pos-order-inclusions",
    ),
    path(
        "inclusions/<uuid:pk>/withdraw",
        room_views.InclusionWithdrawView.as_view(),
        name="pos-inclusion-withdraw",
    ),
    path("events", banquet_views.ServedEventsView.as_view(), name="pos-event-list"),
    path("orders/<uuid:pk>/event", banquet_views.OrderEventView.as_view(), name="pos-order-event"),
    path(
        "orders/<uuid:pk>/event-inclusions",
        banquet_views.EventInclusionsView.as_view(),
        name="pos-order-event-inclusions",
    ),
    path(
        "event-inclusions/<uuid:pk>/withdraw",
        banquet_views.EventInclusionWithdrawView.as_view(),
        name="pos-event-inclusion-withdraw",
    ),
    path(
        "bills/<uuid:pk>/charge-to-event",
        banquet_views.ChargeToEventView.as_view(),
        name="pos-bill-charge-to-event",
    ),
    path(
        "bills/<uuid:pk>/reverse-event-charge",
        banquet_views.ReverseEventChargeView.as_view(),
        name="pos-bill-reverse-event-charge",
    ),
    path("orders/<uuid:pk>/finish", room_views.OrderFinishView.as_view(), name="pos-order-finish"),
    path("customers", bill_views.BillCustomersView.as_view(), name="pos-customer-list"),
    path("pins", order_views.PinListView.as_view(), name="pos-pin-list"),
    path("pins/mine", order_views.MyPinView.as_view(), name="pos-pin-mine"),
    path("pins/<uuid:pk>", order_views.PinDetailView.as_view(), name="pos-pin"),
    path("setup", views.PosSetupView.as_view(), name="pos-setup"),
    path("terminals", views.TerminalListView.as_view(), name="pos-terminal-list"),
    path("terminals/pair", views.TerminalPairView.as_view(), name="pos-terminal-pair"),
    path("terminals/current", views.CurrentTerminalView.as_view(), name="pos-terminal-current"),
    path(
        "terminals/current/servers",
        order_views.TerminalServersView.as_view(),
        name="pos-terminal-servers",
    ),
    path(
        "terminals/current/pin-login",
        order_views.PinLoginView.as_view(),
        name="pos-terminal-pin-login",
    ),
    path(
        "terminals/current/lock",
        order_views.TerminalLockView.as_view(),
        name="pos-terminal-lock",
    ),
    path("sync/bootstrap", sync_views.BootstrapView.as_view(), name="pos-sync-bootstrap"),
    path("sync/operations", sync_views.OperationsView.as_view(), name="pos-sync-operations"),
    path("sync/conflicts", sync_views.ConflictListView.as_view(), name="pos-sync-conflicts"),
    path(
        "sync/conflicts/<uuid:pk>/resolve",
        sync_views.ConflictResolveView.as_view(),
        name="pos-sync-conflict-resolve",
    ),
    path("terminals/<uuid:pk>", views.TerminalDetailView.as_view(), name="pos-terminal"),
    path("terminals/<uuid:pk>/code", views.TerminalCodeView.as_view(), name="pos-terminal-code"),
    path(
        "terminals/<uuid:pk>/revoke", views.TerminalRevokeView.as_view(), name="pos-terminal-revoke"
    ),
]
