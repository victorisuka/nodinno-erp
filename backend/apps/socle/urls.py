from django.urls import path

from . import views

urlpatterns = [
    path("customers", views.CustomerListView.as_view(), name="socle-customer-list"),
    path(
        "customers/duplicates",
        views.DuplicateCheckView.as_view(),
        name="socle-customer-duplicates",
    ),
    path("customers/walk-in", views.WalkInView.as_view(), name="socle-customer-walk-in"),
    path("customers/<uuid:pk>", views.CustomerDetailView.as_view(), name="socle-customer"),
    path(
        "customers/<uuid:pk>/archive",
        views.ArchiveCustomerView.as_view(),
        name="socle-customer-archive",
    ),
    path(
        "customers/<uuid:pk>/reactivate",
        views.ReactivateCustomerView.as_view(),
        name="socle-customer-reactivate",
    ),
    path(
        "customers/<uuid:pk>/anonymise",
        views.AnonymiseCustomerView.as_view(),
        name="socle-customer-anonymise",
    ),
    path(
        "customers/<uuid:pk>/sensitive",
        views.SensitiveView.as_view(),
        name="socle-customer-sensitive",
    ),
]
