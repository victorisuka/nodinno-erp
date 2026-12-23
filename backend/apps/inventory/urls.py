"""Routes du stock."""

from django.urls import path

from . import count_views, report_views, views


def element(prefix, name, resource):
    """Liste, fiche, archivage et réactivation."""
    listing = getattr(views, f"{resource}ListView")
    detail = getattr(views, f"{resource}DetailView")
    status = getattr(views, f"{resource}StatusView")
    return [
        path(prefix, listing.as_view(), name=f"inventory-{name}-list"),
        path(f"{prefix}/<uuid:pk>", detail.as_view(), name=f"inventory-{name}"),
        path(
            f"{prefix}/<uuid:pk>/archive",
            status.as_view(archived=True),
            name=f"inventory-{name}-archive",
        ),
        path(
            f"{prefix}/<uuid:pk>/reactivate",
            status.as_view(archived=False),
            name=f"inventory-{name}-reactivate",
        ),
    ]


urlpatterns = [
    *element("items", "item", "StockItem"),
    *element("warehouses", "warehouse", "Warehouse"),
    path("batches", views.StockBatchListView.as_view(), name="inventory-batch-list"),
    path("batches/<uuid:pk>", views.StockBatchDetailView.as_view(), name="inventory-batch"),
    path("movements", views.MovementListView.as_view(), name="inventory-movement-list"),
    path(
        "movements/<uuid:pk>/reverse",
        views.MovementReverseView.as_view(),
        name="inventory-movement-reverse",
    ),
    path("reports", report_views.StockReportView.as_view(), name="inventory-report"),
    path(
        "reports/export",
        report_views.StockReportExportView.as_view(),
        name="inventory-report-export",
    ),
    path("counts", count_views.CountListView.as_view(), name="inventory-count-list"),
    path("counts/<uuid:pk>", count_views.CountDetailView.as_view(), name="inventory-count"),
    path(
        "counts/<uuid:pk>/lines", count_views.CountLinesView.as_view(), name="inventory-count-lines"
    ),
    path(
        "counts/<uuid:pk>/submit",
        count_views.CountSubmitView.as_view(),
        name="inventory-count-submit",
    ),
    path(
        "counts/<uuid:pk>/reopen",
        count_views.CountReopenView.as_view(),
        name="inventory-count-reopen",
    ),
    path(
        "counts/<uuid:pk>/validate",
        count_views.CountValidateView.as_view(),
        name="inventory-count-validate",
    ),
    path(
        "counts/<uuid:pk>/cancel",
        count_views.CountCancelView.as_view(),
        name="inventory-count-cancel",
    ),
]
