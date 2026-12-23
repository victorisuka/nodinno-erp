"""Routes du stock."""

from django.urls import path

from . import views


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
    path("movements", views.MovementListView.as_view(), name="inventory-movement-list"),
    path(
        "movements/<uuid:pk>/reverse",
        views.MovementReverseView.as_view(),
        name="inventory-movement-reverse",
    ),
]
