"""Routes de la blanchisserie (spécifications, section 14.1)."""

from django.urls import path

from . import batch_views, count_views, views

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
