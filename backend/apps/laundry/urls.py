"""Routes de la blanchisserie (spécifications, section 14.1)."""

from django.urls import path

from . import batch_views, count_views, supply_views, ticket_views, views

urlpatterns = [
    path("balances", views.BalanceView.as_view(), name="laundry-balances"),
    path("options", views.OptionsView.as_view(), name="laundry-options"),
    path("linen-types", views.LinenTypeListView.as_view(), name="laundry-type-list"),
    path("linen-types/<uuid:pk>", views.LinenTypeDetailView.as_view(), name="laundry-type"),
    path(
        "linen-types/<uuid:pk>/archive",
        views.LinenTypeArchiveView.as_view(),
        name="laundry-type-archive",
    ),
    path("places", views.PlaceListView.as_view(), name="laundry-place-list"),
    path("places/<uuid:pk>", views.PlaceDetailView.as_view(), name="laundry-place"),
    path(
        "places/<uuid:pk>/archive", views.PlaceArchiveView.as_view(), name="laundry-place-archive"
    ),
    path("providers", views.ProviderListView.as_view(), name="laundry-provider-list"),
    path("batches", batch_views.BatchListView.as_view(), name="laundry-batch-list"),
    path("batches/billing", batch_views.BillingView.as_view(), name="laundry-billing"),
    path(
        "batches/billing/providers",
        batch_views.BillingProvidersView.as_view(),
        name="laundry-billing-providers",
    ),
    path("batches/<uuid:pk>", batch_views.BatchDetailView.as_view(), name="laundry-batch"),
    *(
        path(f"batches/<uuid:pk>/{name}", view.as_view(), name=f"laundry-batch-{name}")
        for name, view in (
            ("send", batch_views.BatchSendView),
            ("receive", batch_views.BatchReceiveView),
            ("settle", batch_views.BatchSettleView),
            ("close", batch_views.BatchCloseView),
            ("cancel", batch_views.BatchCancelView),
            ("slip", batch_views.BatchSlipView),
            ("unbill", batch_views.BatchUnbillView),
        )
    ),
    path("articles", ticket_views.ArticleListView.as_view(), name="laundry-article-list"),
    path("articles/<uuid:pk>", ticket_views.ArticleDetailView.as_view(), name="laundry-article"),
    path(
        "articles/<uuid:pk>/archive",
        ticket_views.ArticleArchiveView.as_view(),
        name="laundry-article-archive",
    ),
    *(
        path(f"tickets{route}", view.as_view(), name=f"laundry-ticket-{name}")
        for route, name, view in (
            ("", "list", ticket_views.TicketListView),
            ("/options", "options", ticket_views.TicketOptionsView),
            ("/stays", "stays", ticket_views.TicketStaysView),
            ("/customers", "customers", ticket_views.TicketCustomersView),
            ("/preview", "preview", ticket_views.TicketPreviewView),
            ("/claims/<uuid:pk>/decide", "claim-decide", ticket_views.ClaimDecideView),
            ("/photos/<uuid:pk>", "photo", ticket_views.TicketPhotoView),
        )
    ),
    path("tickets/<uuid:pk>", ticket_views.TicketDetailView.as_view(), name="laundry-ticket"),
    *(
        path(f"tickets/<uuid:pk>/{name}", view.as_view(), name=f"laundry-ticket-{name}")
        for name, view in (
            ("confirm", ticket_views.TicketConfirmView),
            ("promise", ticket_views.TicketPromiseView),
            ("start", ticket_views.TicketStartView),
            ("ready", ticket_views.TicketReadyView),
            ("bill", ticket_views.TicketBillView),
            ("hand-over", ticket_views.TicketHandOverView),
            ("leaving", ticket_views.TicketLeavingView),
            ("correct", ticket_views.TicketCorrectView),
            ("cancel", ticket_views.TicketCancelView),
            ("give-up", ticket_views.TicketGiveUpView),
            ("claim", ticket_views.TicketClaimView),
            ("photos", ticket_views.TicketPhotosView),
            ("slip", ticket_views.TicketSlipView),
            ("labels", ticket_views.TicketLabelsView),
        )
    ),
    *(
        path(route, view.as_view(), name=f"laundry-{name}")
        for route, name, view in (
            ("supply", "supply", supply_views.SupplyView),
            ("purchases", "purchase", supply_views.PurchaseView),
            ("programs", "program-list", supply_views.ProgramListView),
            ("programs/<uuid:pk>", "program", supply_views.ProgramDetailView),
            ("programs/<uuid:pk>/archive", "program-archive", supply_views.ProgramArchiveView),
            ("uniforms", "uniform-list", supply_views.UniformListView),
            ("uniforms/people", "uniform-people", supply_views.UniformPeopleView),
            ("uniforms/<uuid:pk>/return", "uniform-return", supply_views.UniformReturnView),
            ("uniforms/<uuid:pk>/swap", "uniform-swap", supply_views.UniformSwapView),
            ("uniforms/<uuid:pk>/lost", "uniform-lost", supply_views.UniformLostView),
            (
                "uniforms/<uuid:pk>/signature",
                "uniform-signature",
                supply_views.UniformSignatureView,
            ),
            ("report", "report", supply_views.ReportView),
        )
    ),
    path("movements", views.MovementListView.as_view(), name="laundry-movement-list"),
    path(
        "movements/<uuid:pk>/reverse",
        views.MovementReverseView.as_view(),
        name="laundry-movement-reverse",
    ),
    path("discards", views.DiscardListView.as_view(), name="laundry-discard-list"),
    path(
        "discards/<uuid:pk>/approve",
        views.DiscardApproveView.as_view(),
        name="laundry-discard-approve",
    ),
    path(
        "discards/<uuid:pk>/refuse",
        views.DiscardRefuseView.as_view(),
        name="laundry-discard-refuse",
    ),
    path("counts", count_views.CountListView.as_view(), name="laundry-count-list"),
    path("counts/<uuid:pk>", count_views.CountDetailView.as_view(), name="laundry-count"),
    path(
        "counts/<uuid:pk>/lines", count_views.CountLinesView.as_view(), name="laundry-count-lines"
    ),
    path(
        "counts/<uuid:pk>/submit",
        count_views.CountSubmitView.as_view(),
        name="laundry-count-submit",
    ),
    path(
        "counts/<uuid:pk>/approve",
        count_views.CountApproveView.as_view(),
        name="laundry-count-approve",
    ),
    path(
        "counts/<uuid:pk>/reopen",
        count_views.CountReopenView.as_view(),
        name="laundry-count-reopen",
    ),
    path(
        "counts/<uuid:pk>/cancel",
        count_views.CountCancelView.as_view(),
        name="laundry-count-cancel",
    ),
]
