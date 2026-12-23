from django.urls import path

from . import entry_views, report_views, views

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
    path("departments", views.DepartmentListView.as_view(), name="accounting-department-list"),
    path(
        "departments/defaults",
        views.DepartmentDefaultsView.as_view(),
        name="accounting-department-defaults",
    ),
    path("departments/<uuid:pk>", views.DepartmentView.as_view(), name="accounting-department"),
    path(
        "third-parties",
        entry_views.ThirdPartyListView.as_view(),
        name="accounting-third-party-list",
    ),
    path(
        "third-parties/<uuid:pk>",
        entry_views.ThirdPartyView.as_view(),
        name="accounting-third-party",
    ),
    path("entries", entry_views.EntryListView.as_view(), name="accounting-entry-list"),
    path("entries/setup", entry_views.EntrySetupView.as_view(), name="accounting-entry-setup"),
    path("entries/rate", entry_views.EntryRateView.as_view(), name="accounting-entry-rate"),
    path("entries/validate", entry_views.EntryBatchView.as_view(), name="accounting-entry-batch"),
    path("entries/<uuid:pk>", entry_views.EntryView.as_view(), name="accounting-entry"),
    path(
        "entries/<uuid:pk>/submit",
        entry_views.EntrySubmitView.as_view(),
        name="accounting-entry-submit",
    ),
    path(
        "entries/<uuid:pk>/validate",
        entry_views.EntryValidateView.as_view(),
        name="accounting-entry-validate",
    ),
    path(
        "entries/<uuid:pk>/send-back",
        entry_views.EntrySendBackView.as_view(),
        name="accounting-entry-send-back",
    ),
    path(
        "entries/<uuid:pk>/correct",
        entry_views.EntryCorrectView.as_view(),
        name="accounting-entry-correct",
    ),
    path(
        "entries/<uuid:pk>/files",
        entry_views.EntryFileListView.as_view(),
        name="accounting-entry-file-list",
    ),
    path(
        "entry-files/<uuid:pk>", entry_views.EntryFileView.as_view(), name="accounting-entry-file"
    ),
    path("reports/balance", report_views.BalanceView.as_view(), name="accounting-balance"),
    path(
        "reports/accounts/<uuid:pk>",
        report_views.AccountLedgerView.as_view(),
        name="accounting-account-ledger",
    ),
    path("reports/chain", report_views.ChainView.as_view(), name="accounting-chain"),
    path("exports", report_views.ExportView.as_view(), name="accounting-export"),
]
