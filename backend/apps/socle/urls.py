from django.urls import path

from . import cash_views as till
from . import export_views as tables
from . import invoice_views as billing
from . import merge_views as merging
from . import payment_views as cash
from . import reconciliation_views as matching
from . import reminder_views as reminder
from . import settings_views as config
from . import statement_views as sendings
from . import views

urlpatterns = [
    path(
        "customers/duplicate-pairs",
        merging.DuplicateListView.as_view(),
        name="socle-customer-duplicate-pairs",
    ),
    path("customers/merge", merging.MergeView.as_view(), name="socle-customer-merge"),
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
    path("currencies", config.CurrencyListView.as_view(), name="socle-currency-list"),
    path("currencies/<uuid:pk>", config.CurrencyDetailView.as_view(), name="socle-currency"),
    path("exchange-rates", config.RateListView.as_view(), name="socle-rate-list"),
    path("conversions", config.ConversionView.as_view(), name="socle-conversion"),
    path("sales-families", config.FamilyListView.as_view(), name="socle-family-list"),
    path("taxes", config.TaxListView.as_view(), name="socle-tax-list"),
    path("taxes/calculate", config.CalculationView.as_view(), name="socle-tax-calculate"),
    path("taxes/<uuid:pk>", config.TaxDetailView.as_view(), name="socle-tax"),
    path("taxes/<uuid:pk>/rates", config.TaxRateView.as_view(), name="socle-tax-rate"),
    path("taxes/<uuid:pk>/close", config.TaxCloseView.as_view(), name="socle-tax-close"),
    path("country-profile", config.CountryProfileView.as_view(), name="socle-country-profile"),
    path(
        "customers/<uuid:pk>/exemptions",
        config.ExemptionListView.as_view(),
        name="socle-exemption-list",
    ),
    path("exemptions/<uuid:pk>/end", config.ExemptionEndView.as_view(), name="socle-exemption-end"),
    path("invoices", billing.InvoiceListView.as_view(), name="socle-invoice-list"),
    path("invoices/continuity", billing.ContinuityView.as_view(), name="socle-invoice-continuity"),
    path("invoices/<uuid:pk>", billing.InvoiceDetailView.as_view(), name="socle-invoice"),
    path(
        "invoices/<uuid:pk>/issue", billing.IssueInvoiceView.as_view(), name="socle-invoice-issue"
    ),
    path("invoices/<uuid:pk>/pdf", billing.InvoicePdfView.as_view(), name="socle-invoice-pdf"),
    path(
        "invoices/<uuid:pk>/approval",
        billing.RequestApprovalView.as_view(),
        name="socle-invoice-approval",
    ),
    path("approvals", billing.ApprovalListView.as_view(), name="socle-approval-list"),
    path(
        "approvals/<uuid:pk>/approve", billing.ApproveView.as_view(), name="socle-approval-approve"
    ),
    path("approvals/<uuid:pk>/refuse", billing.RefuseView.as_view(), name="socle-approval-refuse"),
    path("document-templates", billing.TemplateListView.as_view(), name="socle-template-list"),
    path(
        "document-templates/preview",
        billing.TemplatePreviewView.as_view(),
        name="socle-template-preview",
    ),
    path("payment-methods", cash.PaymentMethodListView.as_view(), name="socle-payment-method-list"),
    path(
        "payment-methods/<uuid:pk>",
        cash.PaymentMethodDetailView.as_view(),
        name="socle-payment-method",
    ),
    path("payments", cash.PaymentListView.as_view(), name="socle-payment-list"),
    path("payments/<uuid:pk>", cash.PaymentDetailView.as_view(), name="socle-payment"),
    path(
        "payments/<uuid:pk>/validate",
        cash.ValidatePaymentView.as_view(),
        name="socle-payment-validate",
    ),
    path(
        "payments/<uuid:pk>/allocations",
        cash.AllocatePaymentView.as_view(),
        name="socle-payment-allocate",
    ),
    path("payments/<uuid:pk>/receipt", cash.ReceiptView.as_view(), name="socle-payment-receipt"),
    path(
        "customers/<uuid:pk>/account",
        cash.CustomerAccountView.as_view(),
        name="socle-customer-account",
    ),
    path(
        "customers/<uuid:pk>/statement",
        cash.CustomerStatementView.as_view(),
        name="socle-customer-statement",
    ),
    path(
        "customers/<uuid:pk>/statement/pdf",
        cash.CustomerStatementPdfView.as_view(),
        name="socle-customer-statement-pdf",
    ),
    path(
        "customers/<uuid:pk>/statement/sendings",
        cash.CustomerStatementSendingView.as_view(),
        name="socle-customer-statement-sendings",
    ),
    path("statement-sendings", sendings.SendingListView.as_view(), name="socle-statement-sendings"),
    path(
        "statement-sendings/owing",
        sendings.OwingView.as_view(),
        name="socle-statement-owing",
    ),
    path(
        "statement-sendings/<uuid:pk>/pdf",
        cash.StatementSendingPdfView.as_view(),
        name="socle-statement-sending-pdf",
    ),
    path(
        "payments/<uuid:pk>/reverse",
        cash.ReversePaymentView.as_view(),
        name="socle-payment-reverse",
    ),
    path(
        "payments/<uuid:pk>/refund", cash.RefundPaymentView.as_view(), name="socle-payment-refund"
    ),
    path("refund-requests", cash.RefundRequestListView.as_view(), name="socle-refund-request-list"),
    path(
        "refund-requests/<uuid:pk>/approve",
        cash.ApproveRefundView.as_view(),
        name="socle-refund-approve",
    ),
    path(
        "refund-requests/<uuid:pk>/refuse",
        cash.RefuseRefundView.as_view(),
        name="socle-refund-refuse",
    ),
    path(
        "invoices/<uuid:pk>/credit-notes",
        billing.CreditNoteView.as_view(),
        name="socle-invoice-credit",
    ),
    path("cash-registers", till.RegisterListView.as_view(), name="socle-cash-register-list"),
    path("cash-registers/<uuid:pk>", till.RegisterDetailView.as_view(), name="socle-cash-register"),
    path(
        "cash-registers/<uuid:pk>/sessions", till.OpenSessionView.as_view(), name="socle-cash-open"
    ),
    path("exports/invoices", tables.InvoiceExportView.as_view(), name="socle-export-invoices"),
    path("exports/payments", tables.PaymentExportView.as_view(), name="socle-export-payments"),
    path("exports/cash-sessions", tables.CashExportView.as_view(), name="socle-export-cash"),
    path("cash-sessions", till.SessionListView.as_view(), name="socle-cash-session-list"),
    path(
        "cash-sessions/current",
        till.CurrentSessionView.as_view(),
        name="socle-cash-session-current",
    ),
    path("cash-sessions/<uuid:pk>", till.SessionDetailView.as_view(), name="socle-cash-session"),
    path(
        "cash-sessions/<uuid:pk>/movements", till.MovementView.as_view(), name="socle-cash-movement"
    ),
    path(
        "cash-sessions/<uuid:pk>/start-closing",
        till.StartClosingView.as_view(),
        name="socle-cash-start-closing",
    ),
    path(
        "cash-sessions/<uuid:pk>/report",
        till.SessionReportView.as_view(),
        name="socle-cash-report",
    ),
    path("cash-sessions/<uuid:pk>/close", till.CloseSessionView.as_view(), name="socle-cash-close"),
    path(
        "cash-sessions/<uuid:pk>/validate",
        till.ValidateSessionView.as_view(),
        name="socle-cash-validate",
    ),
    path(
        "cash-sessions/<uuid:pk>/force-closing",
        till.ForceClosingView.as_view(),
        name="socle-cash-force-closing",
    ),
    path("payments/change", till.ChangePreviewView.as_view(), name="socle-payment-change"),
    path("gift-cards", till.GiftCardListView.as_view(), name="socle-gift-card-list"),
    path("gift-cards/lookup", till.GiftCardLookupView.as_view(), name="socle-gift-card-lookup"),
    path("gift-cards/<uuid:pk>", till.GiftCardDetailView.as_view(), name="socle-gift-card"),
    path(
        "gift-cards/<uuid:pk>/document",
        till.GiftCardDocumentView.as_view(),
        name="socle-gift-card-document",
    ),
    path(
        "invoices/<uuid:pk>/certify",
        billing.RetryCertificationView.as_view(),
        name="socle-invoice-certify",
    ),
    path("bank-statements", matching.StatementListView.as_view(), name="socle-statement-list"),
    path(
        "bank-statements/<uuid:pk>", matching.StatementDetailView.as_view(), name="socle-statement"
    ),
    path(
        "statement-lines/<uuid:pk>/suggestions",
        matching.LineSuggestionsView.as_view(),
        name="socle-line-suggestions",
    ),
    path(
        "statement-lines/<uuid:pk>/match", matching.MatchLineView.as_view(), name="socle-line-match"
    ),
    path(
        "statement-lines/<uuid:pk>/unmatch",
        matching.UnmatchLineView.as_view(),
        name="socle-line-unmatch",
    ),
    path(
        "unmatched-payments",
        matching.UnmatchedPaymentsView.as_view(),
        name="socle-unmatched-payments",
    ),
    path(
        "invoices/<uuid:pk>/split-preview",
        billing.SplitPreviewView.as_view(),
        name="socle-invoice-split-preview",
    ),
    path("invoices/<uuid:pk>/split", billing.SplitIssueView.as_view(), name="socle-invoice-split"),
    path("reminders/overdue", reminder.OverdueView.as_view(), name="socle-overdue"),
    path("reminders", reminder.ReminderListView.as_view(), name="socle-reminder-list"),
    path(
        "reminders/preview", reminder.ReminderPreviewView.as_view(), name="socle-reminder-preview"
    ),
    path("reminders/<uuid:pk>/pdf", reminder.ReminderPdfView.as_view(), name="socle-reminder-pdf"),
    path(
        "reminders/<uuid:pk>/retry",
        reminder.ReminderRetryView.as_view(),
        name="socle-reminder-retry",
    ),
    path(
        "invoices/<uuid:pk>/reminder-pause",
        reminder.PauseView.as_view(),
        name="socle-reminder-pause",
    ),
]
