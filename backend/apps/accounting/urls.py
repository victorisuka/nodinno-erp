from django.urls import path

from . import (
    bank_views,
    document_views,
    entry_views,
    matching_views,
    payable_views,
    report_views,
    statement_views,
    tax_views,
    views,
)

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
    path(
        "source-documents",
        document_views.SourceDocumentListView.as_view(),
        name="accounting-source-document-list",
    ),
    path(
        "source-documents/summary",
        document_views.SourceDocumentSummaryView.as_view(),
        name="accounting-source-document-summary",
    ),
    path(
        "source-documents/replay",
        document_views.SourceDocumentReplayAllView.as_view(),
        name="accounting-source-document-replay-all",
    ),
    path(
        "source-documents/discard",
        document_views.SourceDocumentDiscardAllView.as_view(),
        name="accounting-source-document-discard-all",
    ),
    path(
        "source-documents/<uuid:pk>/replay",
        document_views.SourceDocumentReplayView.as_view(),
        name="accounting-source-document-replay",
    ),
    path(
        "source-documents/<uuid:pk>/discard",
        document_views.SourceDocumentDiscardView.as_view(),
        name="accounting-source-document-discard",
    ),
    path(
        "posting-rules", document_views.PostingRuleListView.as_view(), name="accounting-rule-list"
    ),
    path(
        "posting-rules/setup",
        document_views.PostingRuleSetupView.as_view(),
        name="accounting-rule-setup",
    ),
    path(
        "posting-rules/defaults",
        document_views.PostingRuleDefaultsView.as_view(),
        name="accounting-rule-defaults",
    ),
    path(
        "posting-rules/test",
        document_views.PostingRuleTestAllView.as_view(),
        name="accounting-rule-test-all",
    ),
    path(
        "posting-rules/publish",
        document_views.PostingRulePublishAllView.as_view(),
        name="accounting-rule-publish-all",
    ),
    path(
        "posting-rules/<uuid:pk>", document_views.PostingRuleView.as_view(), name="accounting-rule"
    ),
    path(
        "posting-rules/<uuid:pk>/test",
        document_views.PostingRuleTestView.as_view(),
        name="accounting-rule-test",
    ),
    path(
        "posting-rules/<uuid:pk>/publish",
        document_views.PostingRulePublishView.as_view(),
        name="accounting-rule-publish",
    ),
    path("matchings", matching_views.MatchingListView.as_view(), name="accounting-matching-list"),
    path(
        "matchings/waiting",
        matching_views.MatchingWaitingView.as_view(),
        name="accounting-matching-waiting",
    ),
    path(
        "matchings/open-lines",
        matching_views.OpenLineListView.as_view(),
        name="accounting-matching-open-lines",
    ),
    path(
        "matchings/auto", matching_views.MatchingAutoView.as_view(), name="accounting-matching-auto"
    ),
    path(
        "matchings/<uuid:pk>/undo",
        matching_views.MatchingUndoView.as_view(),
        name="accounting-matching-undo",
    ),
    path(
        "stock-families",
        payable_views.StockFamilyListView.as_view(),
        name="accounting-stock-family-list",
    ),
    path("creditors", payable_views.CreditorListView.as_view(), name="accounting-creditor-list"),
    path(
        "expense-invoices", payable_views.ExpenseListView.as_view(), name="accounting-expense-list"
    ),
    path(
        "expense-invoices/setup",
        payable_views.ExpenseSetupView.as_view(),
        name="accounting-expense-setup",
    ),
    path(
        "expense-invoices/<uuid:pk>", payable_views.ExpenseView.as_view(), name="accounting-expense"
    ),
    path(
        "expense-invoices/<uuid:pk>/file",
        payable_views.ExpenseFileView.as_view(),
        name="accounting-expense-file",
    ),
    path(
        "expense-invoices/<uuid:pk>/submit",
        payable_views.ExpenseSubmitView.as_view(),
        name="accounting-expense-submit",
    ),
    path(
        "expense-invoices/<uuid:pk>/approve",
        payable_views.ExpenseApproveView.as_view(),
        name="accounting-expense-approve",
    ),
    path(
        "expense-invoices/<uuid:pk>/refuse",
        payable_views.ExpenseRefuseView.as_view(),
        name="accounting-expense-refuse",
    ),
    path(
        "expense-invoices/<uuid:pk>/cancel",
        payable_views.ExpenseCancelView.as_view(),
        name="accounting-expense-cancel",
    ),
    path("payables", payable_views.PayableListView.as_view(), name="accounting-payable-list"),
    path(
        "payment-orders",
        payable_views.PaymentOrderListView.as_view(),
        name="accounting-payment-order-list",
    ),
    path(
        "payment-orders/<uuid:pk>",
        payable_views.PaymentOrderView.as_view(),
        name="accounting-payment-order",
    ),
    path(
        "payment-orders/<uuid:pk>/submit",
        payable_views.PaymentOrderSubmitView.as_view(),
        name="accounting-payment-order-submit",
    ),
    path(
        "payment-orders/<uuid:pk>/cancel",
        payable_views.PaymentOrderCancelView.as_view(),
        name="accounting-payment-order-cancel",
    ),
    path(
        "payment-orders/<uuid:pk>/execute",
        payable_views.PaymentOrderExecuteView.as_view(),
        name="accounting-payment-order-execute",
    ),
    path(
        "payment-orders/<uuid:pk>/file",
        payable_views.PaymentOrderFileView.as_view(),
        name="accounting-payment-order-file",
    ),
    path(
        "payment-orders/<uuid:pk>/confirm",
        payable_views.PaymentOrderConfirmView.as_view(),
        name="accounting-payment-order-confirm",
    ),
    path(
        "payment-orders/<uuid:pk>/reverse",
        payable_views.PaymentOrderReverseView.as_view(),
        name="accounting-payment-order-reverse",
    ),
    path("treasury", bank_views.TreasuryView.as_view(), name="accounting-treasury"),
    path(
        "treasury/accounts/<uuid:pk>",
        bank_views.TreasuryAccountView.as_view(),
        name="accounting-treasury-account",
    ),
    path(
        "treasury/accounts/<uuid:pk>/read",
        bank_views.TreasuryReadView.as_view(),
        name="accounting-treasury-read",
    ),
    path(
        "bank-statements",
        bank_views.TreasuryStatementListView.as_view(),
        name="accounting-bank-statement-list",
    ),
    path(
        "bank-statements/<uuid:pk>",
        bank_views.TreasuryStatementView.as_view(),
        name="accounting-bank-statement",
    ),
    path(
        "bank-statements/<uuid:pk>/match",
        bank_views.TreasuryMatchView.as_view(),
        name="accounting-bank-statement-match",
    ),
    path(
        "bank-statements/<uuid:pk>/match-exact",
        bank_views.TreasuryMatchExactView.as_view(),
        name="accounting-bank-statement-match-exact",
    ),
    path(
        "bank-statements/<uuid:pk>/entries",
        bank_views.TreasuryEntryView.as_view(),
        name="accounting-bank-statement-entry",
    ),
    path(
        "bank-statements/<uuid:pk>/clearing",
        bank_views.TreasuryClearingView.as_view(),
        name="accounting-bank-statement-clearing",
    ),
    path(
        "bank-statements/<uuid:pk>/close",
        bank_views.TreasuryCloseView.as_view(),
        name="accounting-bank-statement-close",
    ),
    path(
        "bank-pointings/<uuid:pk>/undo",
        bank_views.PointingUndoView.as_view(),
        name="accounting-bank-pointing-undo",
    ),
    path("tax-returns", tax_views.TaxReturnListView.as_view(), name="accounting-tax-return-list"),
    path("tax-returns/<uuid:pk>", tax_views.TaxReturnView.as_view(), name="accounting-tax-return"),
    path(
        "tax-returns/<uuid:pk>/lines",
        tax_views.TaxReturnLinesView.as_view(),
        name="accounting-tax-return-lines",
    ),
    path(
        "tax-returns/<uuid:pk>/close",
        tax_views.TaxReturnCloseView.as_view(),
        name="accounting-tax-return-close",
    ),
    path("opening", matching_views.OpeningView.as_view(), name="accounting-opening"),
    path("reports/aging", matching_views.AgingView.as_view(), name="accounting-aging"),
    path("reports/balance", report_views.BalanceView.as_view(), name="accounting-balance"),
    path(
        "reports/accounts/<uuid:pk>",
        report_views.AccountLedgerView.as_view(),
        name="accounting-account-ledger",
    ),
    path("reports/chain", report_views.ChainView.as_view(), name="accounting-chain"),
    path(
        "reports/statements",
        statement_views.StatementsView.as_view(),
        name="accounting-statements",
    ),
    path("exports/pdf", statement_views.BookPdfView.as_view(), name="accounting-export-pdf"),
    path(
        "statement-tables",
        statement_views.StatementTableListView.as_view(),
        name="accounting-table-list",
    ),
    path(
        "statement-tables/import",
        statement_views.StatementTableImportView.as_view(),
        name="accounting-table-import",
    ),
    path(
        "statement-tables/<uuid:pk>",
        statement_views.StatementTableView.as_view(),
        name="accounting-table",
    ),
    path(
        "statement-tables/<uuid:pk>/publish",
        statement_views.StatementTablePublishView.as_view(),
        name="accounting-table-publish",
    ),
    path(
        "statement-tables/<uuid:pk>/file",
        statement_views.StatementTableFileView.as_view(),
        name="accounting-table-file",
    ),
    path("seals", statement_views.SealListView.as_view(), name="accounting-seal-list"),
    path(
        "periods/<uuid:pk>/seal-checks",
        statement_views.SealChecksView.as_view(),
        name="accounting-seal-checks",
    ),
    path(
        "seals/<uuid:pk>/confirm",
        statement_views.SealConfirmView.as_view(),
        name="accounting-seal-confirm",
    ),
    path(
        "seals/<uuid:pk>/cancel",
        statement_views.SealCancelView.as_view(),
        name="accounting-seal-cancel",
    ),
    path(
        "seals/<uuid:pk>/books/<str:kind>",
        statement_views.SealedBookView.as_view(),
        name="accounting-seal-book",
    ),
    path("exports", report_views.ExportView.as_view(), name="accounting-export"),
]
