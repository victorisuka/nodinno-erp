"""Routes du point de vente ; les actions d'état ont leur propre route (12)."""

from django.urls import path

from . import order_views, views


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
    path(
        "outlets/<uuid:pk>/floor-plan", order_views.FloorPlanView.as_view(), name="pos-floor-plan"
    ),
    path("outlets/<uuid:pk>/service", order_views.ServiceView.as_view(), name="pos-service"),
    path("outlets/<uuid:pk>/sale-menu", order_views.SaleMenuView.as_view(), name="pos-sale-menu"),
    path("orders", order_views.OrderListView.as_view(), name="pos-order-list"),
    path("orders/<uuid:pk>", order_views.OrderDetailView.as_view(), name="pos-order"),
    path("orders/<uuid:pk>/cancel", order_views.OrderCancelView.as_view(), name="pos-order-cancel"),
    path("orders/<uuid:pk>/lines", order_views.OrderLineListView.as_view(), name="pos-line-list"),
    path("order-lines/<uuid:pk>", order_views.OrderLineDetailView.as_view(), name="pos-line"),
    path("setup", views.PosSetupView.as_view(), name="pos-setup"),
    path("terminals", views.TerminalListView.as_view(), name="pos-terminal-list"),
    path("terminals/pair", views.TerminalPairView.as_view(), name="pos-terminal-pair"),
    path("terminals/current", views.CurrentTerminalView.as_view(), name="pos-terminal-current"),
    path("terminals/<uuid:pk>", views.TerminalDetailView.as_view(), name="pos-terminal"),
    path("terminals/<uuid:pk>/code", views.TerminalCodeView.as_view(), name="pos-terminal-code"),
    path(
        "terminals/<uuid:pk>/revoke", views.TerminalRevokeView.as_view(), name="pos-terminal-revoke"
    ),
]
