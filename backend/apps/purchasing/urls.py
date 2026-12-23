from django.urls import path

from . import views

urlpatterns = [
    path("setup", views.SetupView.as_view(), name="purchasing-setup"),
    path("categories", views.CategoryListView.as_view(), name="purchasing-category-list"),
    path("categories/<uuid:pk>", views.CategoryView.as_view(), name="purchasing-category"),
    path("payment-terms", views.TermListView.as_view(), name="purchasing-term-list"),
    path("payment-terms/<uuid:pk>", views.TermView.as_view(), name="purchasing-term"),
    path("suppliers", views.SupplierListView.as_view(), name="purchasing-supplier-list"),
    path("suppliers/import", views.SupplierImportView.as_view(), name="purchasing-supplier-import"),
    path("suppliers/<uuid:pk>", views.SupplierDetailView.as_view(), name="purchasing-supplier"),
    path(
        "suppliers/<uuid:pk>/open",
        views.SupplierOpenView.as_view(),
        name="purchasing-supplier-open",
    ),
    path(
        "suppliers/<uuid:pk>/close",
        views.SupplierOpenView.as_view(opened=False),
        name="purchasing-supplier-close",
    ),
    path(
        "suppliers/<uuid:pk>/block",
        views.SupplierBlockView.as_view(),
        name="purchasing-supplier-block",
    ),
    path(
        "suppliers/<uuid:pk>/unblock",
        views.SupplierUnblockView.as_view(),
        name="purchasing-supplier-unblock",
    ),
    path(
        "suppliers/<uuid:pk>/archive",
        views.SupplierStatusView.as_view(),
        name="purchasing-supplier-archive",
    ),
    path(
        "suppliers/<uuid:pk>/reactivate",
        views.SupplierStatusView.as_view(archived=False),
        name="purchasing-supplier-reactivate",
    ),
    path(
        "suppliers/<uuid:pk>/merge",
        views.SupplierMergeView.as_view(),
        name="purchasing-supplier-merge",
    ),
    path(
        "suppliers/<uuid:pk>/documents",
        views.SupplierDocumentListView.as_view(),
        name="purchasing-supplier-document-list",
    ),
    path(
        "suppliers/<uuid:pk>/bank-accounts",
        views.BankAccountListView.as_view(),
        name="purchasing-bank-list",
    ),
    path(
        "supplier-documents/<uuid:pk>",
        views.SupplierDocumentView.as_view(),
        name="purchasing-supplier-document",
    ),
    path(
        "bank-accounts/<uuid:pk>/reveal",
        views.BankAccountRevealView.as_view(),
        name="purchasing-bank-reveal",
    ),
    path(
        "bank-accounts/<uuid:pk>/confirm",
        views.BankAccountDecisionView.as_view(),
        name="purchasing-bank-confirm",
    ),
    path(
        "bank-accounts/<uuid:pk>/reject",
        views.BankAccountDecisionView.as_view(accepted=False),
        name="purchasing-bank-reject",
    ),
    path("supplier-items", views.SupplierItemListView.as_view(), name="purchasing-item-list"),
    path("supplier-items/<uuid:pk>", views.SupplierItemView.as_view(), name="purchasing-item"),
    path(
        "supplier-items/<uuid:pk>/archive",
        views.SupplierItemStatusView.as_view(),
        name="purchasing-item-archive",
    ),
    path(
        "supplier-items/<uuid:pk>/reactivate",
        views.SupplierItemStatusView.as_view(archived=False),
        name="purchasing-item-reactivate",
    ),
    path(
        "supplier-items/<uuid:pk>/prices",
        views.SupplierPriceListView.as_view(),
        name="purchasing-price-list",
    ),
    path(
        "supplier-prices/<uuid:pk>/end",
        views.SupplierPriceEndView.as_view(),
        name="purchasing-price-end",
    ),
]
