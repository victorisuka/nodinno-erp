"""Routes de la maintenance (spécifications, section 14.1)."""

from django.urls import path

from . import cost_views, plan_views, views, work_views

urlpatterns = [
    path("board", work_views.BoardView.as_view(), name="maintenance-board"),
    path("planning", work_views.PlanningView.as_view(), name="maintenance-planning"),
    path("photos/<uuid:pk>", work_views.PhotoView.as_view(), name="maintenance-photo"),
    # Lieux et listes.
    path("locations", views.LocationListView.as_view(), name="maintenance-location-list"),
    path("locations/rooms", views.LocationRoomsView.as_view(), name="maintenance-location-rooms"),
    path("locations/<uuid:pk>", views.LocationView.as_view(), name="maintenance-location"),
    path(
        "locations/<uuid:pk>/archive",
        views.LocationArchiveView.as_view(),
        name="maintenance-location-archive",
    ),
    path(
        "locations/<uuid:pk>/reactivate",
        views.LocationReactivateView.as_view(),
        name="maintenance-location-reactivate",
    ),
    path("families", views.FamilyListView.as_view(), name="maintenance-family-list"),
    path("families/<uuid:pk>", views.FamilyView.as_view(), name="maintenance-family"),
    path("teams", views.TeamListView.as_view(), name="maintenance-team-list"),
    path("teams/<uuid:pk>", views.TeamView.as_view(), name="maintenance-team"),
    # Équipements.
    path("equipment", views.EquipmentListView.as_view(), name="maintenance-equipment-list"),
    path(
        "equipment/options",
        views.EquipmentOptionsView.as_view(),
        name="maintenance-equipment-options",
    ),
    path("equipment/<uuid:pk>", views.EquipmentView.as_view(), name="maintenance-equipment"),
    path(
        "equipment/<uuid:pk>/move",
        views.EquipmentMoveView.as_view(),
        name="maintenance-equipment-move",
    ),
    path(
        "equipment/<uuid:pk>/status",
        views.EquipmentStatusView.as_view(),
        name="maintenance-equipment-status",
    ),
    path(
        "equipment/<uuid:pk>/history",
        views.EquipmentHistoryView.as_view(),
        name="maintenance-equipment-history",
    ),
    path(
        "equipment/<uuid:pk>/readings",
        views.EquipmentReadingView.as_view(),
        name="maintenance-equipment-readings",
    ),
    path(
        "equipment/<uuid:pk>/photo",
        views.EquipmentPhotoView.as_view(),
        name="maintenance-equipment-photo",
    ),
    path(
        "equipment/<uuid:pk>/manual",
        views.EquipmentManualView.as_view(),
        name="maintenance-equipment-manual",
    ),
    # Préventif.
    path("plans", plan_views.PlanListView.as_view(), name="maintenance-plan-list"),
    path("plans/options", plan_views.PlanOptionsView.as_view(), name="maintenance-plan-options"),
    path("plans/load", plan_views.PlanLoadView.as_view(), name="maintenance-plan-load"),
    path("plans/run", plan_views.PlanRunView.as_view(), name="maintenance-plan-run"),
    path("plans/<uuid:pk>", plan_views.PlanView.as_view(), name="maintenance-plan"),
    path(
        "plans/<uuid:pk>/archive",
        plan_views.PlanArchiveView.as_view(),
        name="maintenance-plan-archive",
    ),
    path("plans/<uuid:pk>/skip", plan_views.PlanSkipView.as_view(), name="maintenance-plan-skip"),
    # Contrats et contrôles obligatoires.
    path("contracts", plan_views.ContractListView.as_view(), name="maintenance-contract-list"),
    path(
        "contracts/options",
        plan_views.ContractOptionsView.as_view(),
        name="maintenance-contract-options",
    ),
    path("contracts/<uuid:pk>", plan_views.ContractView.as_view(), name="maintenance-contract"),
    path(
        "contracts/<uuid:pk>/archive",
        plan_views.ContractArchiveView.as_view(),
        name="maintenance-contract-archive",
    ),
    path(
        "contracts/<uuid:pk>/file",
        plan_views.ContractFileView.as_view(),
        name="maintenance-contract-file",
    ),
    path(
        "inspections", plan_views.InspectionListView.as_view(), name="maintenance-inspection-list"
    ),
    path(
        "inspections/<uuid:pk>",
        plan_views.InspectionView.as_view(),
        name="maintenance-inspection",
    ),
    path(
        "inspections/<uuid:pk>/archive",
        plan_views.InspectionArchiveView.as_view(),
        name="maintenance-inspection-archive",
    ),
    path(
        "inspections/<uuid:pk>/reports",
        plan_views.InspectionReportsView.as_view(),
        name="maintenance-inspection-reports",
    ),
    path(
        "inspection-reports/<uuid:pk>",
        plan_views.InspectionReportView.as_view(),
        name="maintenance-inspection-report",
    ),
    # Demandes.
    path("requests", work_views.RequestListView.as_view(), name="maintenance-request-list"),
    path(
        "requests/options",
        views.ReportOptionsView.as_view(),
        name="maintenance-request-options",
    ),
    path(
        "requests/similar",
        work_views.RequestSimilarView.as_view(),
        name="maintenance-request-similar",
    ),
    path("requests/<uuid:pk>", work_views.RequestView.as_view(), name="maintenance-request"),
    *(
        path(f"requests/<uuid:pk>/{action}", view.as_view(), name=f"maintenance-request-{action}")
        for action, view in {
            "join": work_views.RequestJoinView,
            "assign": work_views.RequestAssignView,
            "priority": work_views.RequestPriorityView,
            "reject": work_views.RequestRejectView,
            "reopen": work_views.RequestReopenView,
            "photos": work_views.RequestPhotoView,
        }.items()
    ),
    # Ordres de travail.
    path("work-orders", work_views.WorkOrderListView.as_view(), name="maintenance-order-list"),
    path("my-work-orders", work_views.MyWorkView.as_view(), name="maintenance-my-work"),
    path("work-orders/options", views.OrderOptionsView.as_view(), name="maintenance-order-options"),
    path("work-orders/<uuid:pk>", work_views.WorkOrderView.as_view(), name="maintenance-order"),
    *(
        path(f"work-orders/<uuid:pk>/{action}", view.as_view(), name=f"maintenance-order-{action}")
        for action, view in {
            "plan": work_views.WorkOrderPlanView,
            "start": work_views.WorkOrderStartView,
            "pause": work_views.WorkOrderPauseView,
            "finish": work_views.WorkOrderFinishView,
            "check": work_views.WorkOrderCheckView,
            "close": work_views.WorkOrderCloseView,
            "cancel": work_views.WorkOrderCancelView,
            "times": work_views.WorkOrderTimeListView,
            "photos": work_views.WorkOrderPhotoView,
            "gestures": work_views.WorkOrderGestureView,
            "block-room": work_views.WorkOrderBlockRoomView,
        }.items()
    ),
    path(
        "work-orders/<uuid:pk>/tasks/<uuid:task_id>",
        work_views.WorkOrderTaskView.as_view(),
        name="maintenance-order-task",
    ),
    path(
        "work-orders/<uuid:pk>/times/<uuid:time_id>",
        work_views.WorkOrderTimeView.as_view(),
        name="maintenance-order-time",
    ),
    # Pièces et coûts.
    path("parts/options", cost_views.PartOptionsView.as_view(), name="maintenance-part-options"),
    path(
        "provider-invoices",
        cost_views.ProviderInvoiceView.as_view(),
        name="maintenance-provider-invoices",
    ),
    *(
        path(f"work-orders/<uuid:pk>/{action}", view.as_view(), name=f"maintenance-order-{action}")
        for action, view in {
            "parts": cost_views.WorkOrderPartListView,
            "part-requests": cost_views.WorkOrderPartRequestView,
            "costs": cost_views.WorkOrderCostView,
            "expenses": cost_views.WorkOrderExpenseListView,
            "slip": cost_views.WorkOrderSlipView,
        }.items()
    ),
    path(
        "work-orders/<uuid:pk>/parts/<uuid:part_id>",
        cost_views.WorkOrderPartView.as_view(),
        name="maintenance-order-part",
    ),
    path(
        "work-orders/<uuid:pk>/expenses/<uuid:expense_id>",
        cost_views.WorkOrderExpenseView.as_view(),
        name="maintenance-order-expense",
    ),
    path("reports", cost_views.MaintenanceReportView.as_view(), name="maintenance-reports"),
]
