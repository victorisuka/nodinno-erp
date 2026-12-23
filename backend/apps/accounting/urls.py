from django.urls import path

from . import views

urlpatterns = [
    path("ledger", views.LedgerView.as_view(), name="accounting-ledger"),
    path("ledger/activate", views.LedgerActivateView.as_view(), name="accounting-ledger-activate"),
    path("accounts", views.AccountListView.as_view(), name="accounting-account-list"),
    path("accounts/import", views.AccountImportView.as_view(), name="accounting-account-import"),
    path("accounts/<uuid:pk>", views.AccountView.as_view(), name="accounting-account"),
    path(
        "accounts/<uuid:pk>/status",
        views.AccountStatusView.as_view(),
        name="accounting-account-status",
    ),
    path("journals", views.JournalListView.as_view(), name="accounting-journal-list"),
    path("journals/<uuid:pk>", views.JournalView.as_view(), name="accounting-journal"),
    path("fiscal-years", views.FiscalYearListView.as_view(), name="accounting-year-list"),
    path(
        "periods/<uuid:pk>/checks",
        views.PeriodChecksView.as_view(),
        name="accounting-period-checks",
    ),
    path("periods/<uuid:pk>/open", views.PeriodOpenView.as_view(), name="accounting-period-open"),
    path(
        "periods/<uuid:pk>/close", views.PeriodCloseView.as_view(), name="accounting-period-close"
    ),
    path(
        "periods/<uuid:pk>/reopen",
        views.PeriodReopenView.as_view(),
        name="accounting-period-reopen",
    ),
    path(
        "periods/<uuid:pk>/reopen/confirm",
        views.PeriodReopenConfirmView.as_view(),
        name="accounting-period-reopen-confirm",
    ),
    path(
        "periods/<uuid:pk>/reopen/cancel",
        views.PeriodReopenCancelView.as_view(),
        name="accounting-period-reopen-cancel",
    ),
]
