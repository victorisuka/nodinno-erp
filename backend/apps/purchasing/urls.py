from django.urls import path

from . import direct_views, order_views, receipt_views, report_views, request_views, views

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
    path("taxes", order_views.PurchaseTaxListView.as_view(), name="purchasing-tax-list"),
    path("taxes/<uuid:pk>", order_views.PurchaseTaxView.as_view(), name="purchasing-tax"),
    path(
        "departments", order_views.DepartmentListView.as_view(), name="purchasing-department-list"
    ),
    path(
        "departments/<uuid:pk>", order_views.DepartmentView.as_view(), name="purchasing-department"
    ),
    path(
        "requests/setup", request_views.RequestSetupView.as_view(), name="purchasing-request-setup"
    ),
    path(
        "requests/to-order",
        request_views.RequestToOrderView.as_view(),
        name="purchasing-request-to-order",
    ),
    path("requests/plan", request_views.RequestPlanView.as_view(), name="purchasing-request-plan"),
    path(
        "requests/convert",
        request_views.RequestConvertView.as_view(),
        name="purchasing-request-convert",
    ),
    path("requests", request_views.RequestListView.as_view(), name="purchasing-request-list"),
    path(
        "requests/<uuid:pk>", request_views.RequestDetailView.as_view(), name="purchasing-request"
    ),
    path(
        "requests/<uuid:pk>/submit",
        request_views.RequestSubmitView.as_view(),
        name="purchasing-request-submit",
    ),
    path(
        "requests/<uuid:pk>/approve",
        request_views.RequestApproveView.as_view(),
        name="purchasing-request-approve",
    ),
    path(
        "requests/<uuid:pk>/reject",
        request_views.RequestRejectView.as_view(),
        name="purchasing-request-reject",
    ),
    path(
        "requests/<uuid:pk>/return",
        request_views.RequestReturnView.as_view(),
        name="purchasing-request-return",
    ),
    path(
        "requests/<uuid:pk>/cancel",
        request_views.RequestCancelView.as_view(),
        name="purchasing-request-cancel",
    ),
    path(
        "requests/<uuid:pk>/duplicate",
        request_views.RequestDuplicateView.as_view(),
        name="purchasing-request-duplicate",
    ),
    path(
        "requests/<uuid:pk>/files",
        request_views.RequestFileListView.as_view(),
        name="purchasing-request-file-list",
    ),
    path(
        "request-files/<uuid:pk>",
        request_views.RequestFileView.as_view(),
        name="purchasing-request-file",
    ),
    path("orders/setup", order_views.OrderSetupView.as_view(), name="purchasing-order-setup"),
    path("orders", order_views.OrderListView.as_view(), name="purchasing-order-list"),
    path("orders/<uuid:pk>", order_views.OrderDetailView.as_view(), name="purchasing-order"),
    path(
        "orders/<uuid:pk>/submit",
        order_views.OrderSubmitView.as_view(),
        name="purchasing-order-submit",
    ),
    path(
        "orders/<uuid:pk>/revise",
        order_views.OrderReviseView.as_view(),
        name="purchasing-order-revise",
    ),
    path(
        "orders/<uuid:pk>/details",
        order_views.OrderDetailsView.as_view(),
        name="purchasing-order-details",
    ),
    path(
        "orders/<uuid:pk>/confirm",
        order_views.OrderConfirmView.as_view(),
        name="purchasing-order-confirm",
    ),
    path(
        "orders/<uuid:pk>/send",
        order_views.OrderSendView.as_view(),
        name="purchasing-order-send",
    ),
    path(
        "orders/<uuid:pk>/chase",
        order_views.OrderChaseView.as_view(),
        name="purchasing-order-chase",
    ),
    path("board", report_views.BoardView.as_view(), name="purchasing-board"),
    path("reports", report_views.PurchaseReportView.as_view(), name="purchasing-report"),
    path(
        "reports/export",
        report_views.PurchaseReportExportView.as_view(),
        name="purchasing-report-export",
    ),
    path("price-history", report_views.PriceHistoryView.as_view(), name="purchasing-price-history"),
    path(
        "orders/<uuid:pk>/close",
        order_views.OrderCloseView.as_view(),
        name="purchasing-order-close",
    ),
    path(
        "orders/<uuid:pk>/cancel",
        order_views.OrderCancelView.as_view(),
        name="purchasing-order-cancel",
    ),
    path(
        "orders/<uuid:pk>/pdf",
        order_views.OrderPdfView.as_view(),
        name="purchasing-order-pdf",
    ),
    path(
        "direct-purchases",
        direct_views.DirectPurchaseListView.as_view(),
        name="purchasing-direct-list",
    ),
    path(
        "direct-purchases/<uuid:pk>/cancel",
        direct_views.DirectPurchaseCancelView.as_view(),
        name="purchasing-direct-cancel",
    ),
    path(
        "direct-purchases/<uuid:pk>/photo",
        direct_views.DirectPurchasePhotoView.as_view(),
        name="purchasing-direct-photo",
    ),
    path(
        "deliveries",
        receipt_views.ExpectedDeliveryListView.as_view(),
        name="purchasing-delivery-list",
    ),
    path(
        "receipts",
        receipt_views.ReceiptListView.as_view(),
        name="purchasing-receipt-list",
    ),
    path(
        "receipts/<uuid:pk>",
        receipt_views.ReceiptDetailView.as_view(),
        name="purchasing-receipt",
    ),
    path(
        "receipts/<uuid:pk>/validate",
        receipt_views.ReceiptValidateView.as_view(),
        name="purchasing-receipt-validate",
    ),
    path(
        "receipts/<uuid:pk>/ask",
        receipt_views.ReceiptAskView.as_view(),
        name="purchasing-receipt-ask",
    ),
    path(
        "receipts/<uuid:pk>/reverse",
        receipt_views.ReceiptReverseView.as_view(),
        name="purchasing-receipt-reverse",
    ),
    path(
        "receipts/<uuid:pk>/photo",
        receipt_views.ReceiptPhotoView.as_view(),
        name="purchasing-receipt-photo",
    ),
    path(
        "receipts/<uuid:pk>/pdf",
        receipt_views.ReceiptPdfView.as_view(),
        name="purchasing-receipt-pdf",
    ),
]
