"""Routes des ressources humaines (spécifications RH, section 13.1)."""

from django.urls import path

from . import (
    clock_views,
    config_views,
    contract_views,
    hours_views,
    journey_views,
    leave_views,
    own_leave_views,
    own_time_views,
    own_views,
    payroll_views,
    planning_views,
    social_views,
    swap_views,
    tip_views,
    training_views,
    views,
)

urlpatterns = [
    path("options", views.HrOptionsView.as_view(), name="hr-options"),
    path("employees", views.EmployeeListView.as_view(), name="hr-employee-list"),
    path("employees/<uuid:pk>", views.EmployeeDetailView.as_view(), name="hr-employee"),
    path(
        "employees/<uuid:pk>/archive",
        views.EmployeeArchiveView.as_view(),
        name="hr-employee-archive",
    ),
    path("employees/<uuid:pk>/photo", views.EmployeePhotoView.as_view(), name="hr-employee-photo"),
    path(
        "employees/<uuid:pk>/private",
        views.EmployeePrivateView.as_view(),
        name="hr-employee-private",
    ),
    path(
        "employees/<uuid:pk>/assignments",
        views.AssignmentListView.as_view(),
        name="hr-assignment-list",
    ),
    path("assignments/<uuid:pk>", views.AssignmentDetailView.as_view(), name="hr-assignment"),
    path("accounts", views.FreeAccountView.as_view(), name="hr-account-list"),
    path(
        "employees/<uuid:pk>/account",
        views.EmployeeAccountView.as_view(),
        name="hr-employee-account",
    ),
    path(
        "employees/<uuid:pk>/invitation",
        views.EmployeeInvitationView.as_view(),
        name="hr-employee-invitation",
    ),
    path(
        "employees/<uuid:pk>/bank-accounts",
        views.EmployeeBankView.as_view(),
        name="hr-employee-bank",
    ),
    path("bank-accounts/pending", views.PendingBankView.as_view(), name="hr-bank-pending"),
    path("bank-accounts/<uuid:pk>/reveal", views.BankRevealView.as_view(), name="hr-bank-reveal"),
    path(
        "bank-accounts/<uuid:pk>/confirm", views.BankConfirmView.as_view(), name="hr-bank-confirm"
    ),
    path("bank-accounts/<uuid:pk>/reject", views.BankRejectView.as_view(), name="hr-bank-reject"),
    path("departments", config_views.DepartmentListView.as_view(), name="hr-department-list"),
    path(
        "departments/<uuid:pk>", config_views.DepartmentDetailView.as_view(), name="hr-department"
    ),
    path(
        "departments/<uuid:pk>/archive",
        config_views.DepartmentArchiveView.as_view(),
        name="hr-department-archive",
    ),
    path("managers", config_views.ManagerListView.as_view(), name="hr-manager-list"),
    path("positions", config_views.PositionListView.as_view(), name="hr-position-list"),
    path("positions/<uuid:pk>", config_views.PositionDetailView.as_view(), name="hr-position"),
    path(
        "positions/<uuid:pk>/archive",
        config_views.PositionArchiveView.as_view(),
        name="hr-position-archive",
    ),
    path(
        "contract-options", contract_views.ContractOptionsView.as_view(), name="hr-contract-options"
    ),
    path(
        "employees/<uuid:pk>/contracts",
        contract_views.ContractListView.as_view(),
        name="hr-contract-list",
    ),
    path("contracts/<uuid:pk>", contract_views.ContractDetailView.as_view(), name="hr-contract"),
    path(
        "contracts/<uuid:pk>/check",
        contract_views.ContractCheckView.as_view(),
        name="hr-contract-check",
    ),
    path(
        "contracts/<uuid:pk>/sign",
        contract_views.ContractSignView.as_view(),
        name="hr-contract-sign",
    ),
    path(
        "contracts/<uuid:pk>/amendment",
        contract_views.ContractAmendmentView.as_view(),
        name="hr-contract-amendment",
    ),
    path(
        "contracts/<uuid:pk>/amendment/sign",
        contract_views.ContractAmendmentSignView.as_view(),
        name="hr-contract-amendment-sign",
    ),
    path(
        "contracts/<uuid:pk>/suspend",
        contract_views.ContractSuspendView.as_view(),
        name="hr-contract-suspend",
    ),
    path(
        "contracts/<uuid:pk>/resume",
        contract_views.ContractResumeView.as_view(),
        name="hr-contract-resume",
    ),
    path(
        "contracts/<uuid:pk>/terminate",
        contract_views.ContractTerminateView.as_view(),
        name="hr-contract-terminate",
    ),
    path(
        "contracts/<uuid:pk>/abandon",
        contract_views.ContractAbandonView.as_view(),
        name="hr-contract-abandon",
    ),
    path(
        "contracts/<uuid:pk>/certificate",
        contract_views.ContractCertificateView.as_view(),
        name="hr-contract-certificate",
    ),
    path(
        "contract-versions/<uuid:pk>/salary",
        contract_views.ContractSalaryView.as_view(),
        name="hr-contract-salary",
    ),
    path(
        "contract-versions/<uuid:pk>/file",
        contract_views.ContractFileView.as_view(),
        name="hr-contract-file",
    ),
    path(
        "contract-versions/<uuid:pk>/document",
        contract_views.ContractDocumentView.as_view(),
        name="hr-contract-document",
    ),
    path(
        "employees/<uuid:pk>/documents",
        contract_views.EmployeeDocumentsView.as_view(),
        name="hr-document-list",
    ),
    path("documents/<uuid:pk>", contract_views.EmployeeDocumentView.as_view(), name="hr-document"),
    path("deadlines", contract_views.DeadlineListView.as_view(), name="hr-deadline-list"),
    path("social-profile", social_views.SocialProfileView.as_view(), name="hr-social-profile"),
    path(
        "social-rules/<uuid:pk>/withdraw",
        social_views.SocialRuleWithdrawView.as_view(),
        name="hr-social-rule-withdraw",
    ),
    path("templates", social_views.HrTemplateListView.as_view(), name="hr-template-list"),
    path("shift-options", planning_views.PlanningOptionsView.as_view(), name="hr-shift-options"),
    path("shift-patterns", planning_views.ShiftPatternListView.as_view(), name="hr-pattern-list"),
    path(
        "shift-patterns/<uuid:pk>",
        planning_views.ShiftPatternDetailView.as_view(),
        name="hr-pattern",
    ),
    path("schedules", planning_views.ScheduleListView.as_view(), name="hr-schedule-list"),
    path("schedules/<uuid:pk>", planning_views.ScheduleDetailView.as_view(), name="hr-schedule"),
    path(
        "schedules/<uuid:pk>/check",
        planning_views.ScheduleCheckView.as_view(),
        name="hr-schedule-check",
    ),
    path(
        "schedules/<uuid:pk>/publish",
        planning_views.SchedulePublishView.as_view(),
        name="hr-schedule-publish",
    ),
    path(
        "schedules/<uuid:pk>/document",
        planning_views.ScheduleDocumentView.as_view(),
        name="hr-schedule-document",
    ),
    path(
        "schedules/<uuid:pk>/shifts",
        planning_views.ScheduleShiftsView.as_view(),
        name="hr-shift-list",
    ),
    path("shifts/<uuid:pk>", planning_views.ShiftDetailView.as_view(), name="hr-shift"),
    path("shifts/fill", planning_views.ShiftFillView.as_view(), name="hr-shift-fill"),
    path("staffing-needs", planning_views.StaffingNeedView.as_view(), name="hr-need-list"),
    path("staffing-proposals", swap_views.NeedProposalView.as_view(), name="hr-need-proposal-list"),
    path("staffing-rules", swap_views.StaffingRuleListView.as_view(), name="hr-staffing-rule-list"),
    path(
        "staffing-rules/<uuid:pk>",
        swap_views.StaffingRuleDetailView.as_view(),
        name="hr-staffing-rule",
    ),
    path("shift-swaps", swap_views.SwapListView.as_view(), name="hr-swap-list"),
    path("shift-swaps/<uuid:pk>/check", swap_views.SwapCheckView.as_view(), name="hr-swap-check"),
    path(
        "shift-swaps/<uuid:pk>/approve",
        swap_views.SwapApproveView.as_view(),
        name="hr-swap-approve",
    ),
    path(
        "shift-swaps/<uuid:pk>/refuse", swap_views.SwapRefuseView.as_view(), name="hr-swap-refuse"
    ),
    path("me/swaps", swap_views.OwnSwapListView.as_view(), name="hr-own-swap-list"),
    path("me/swaps/options", swap_views.OwnSwapOptionsView.as_view(), name="hr-own-swap-options"),
    path(
        "me/swaps/<uuid:pk>/answer",
        swap_views.OwnSwapAnswerView.as_view(),
        name="hr-own-swap-answer",
    ),
    path("tip-pools", tip_views.TipDeskView.as_view(), name="hr-tip-pool-list"),
    path("tip-pools/<uuid:pk>", tip_views.TipPoolView.as_view(), name="hr-tip-pool"),
    path(
        "tip-pools/<uuid:pk>/compute",
        tip_views.TipPoolComputeView.as_view(),
        name="hr-tip-pool-compute",
    ),
    path(
        "tip-pools/<uuid:pk>/distribute",
        tip_views.TipPoolDistributeView.as_view(),
        name="hr-tip-pool-distribute",
    ),
    path(
        "tip-pools/<uuid:pk>/document",
        tip_views.TipPoolDocumentView.as_view(),
        name="hr-tip-pool-document",
    ),
    path("tip-rules", tip_views.TipRuleListView.as_view(), name="hr-tip-rule-list"),
    path("tip-rules/<uuid:pk>", tip_views.TipRuleDetailView.as_view(), name="hr-tip-rule"),
    path("reports", tip_views.HrReportView.as_view(), name="hr-report"),
    path("loans", planning_views.LoanListView.as_view(), name="hr-loan-list"),
    path("loans/<uuid:pk>", planning_views.LoanAnswerView.as_view(), name="hr-loan"),
    path("leave-requests", leave_views.LeaveRequestListView.as_view(), name="hr-leave-list"),
    path("leave-requests/<uuid:pk>", leave_views.LeaveRequestDetailView.as_view(), name="hr-leave"),
    path(
        "leave-requests/<uuid:pk>/approve",
        leave_views.LeaveApproveView.as_view(),
        name="hr-leave-approve",
    ),
    path(
        "leave-requests/<uuid:pk>/refuse",
        leave_views.LeaveRefuseView.as_view(),
        name="hr-leave-refuse",
    ),
    path(
        "leave-requests/<uuid:pk>/offer",
        leave_views.LeaveOfferView.as_view(),
        name="hr-leave-offer",
    ),
    path(
        "leave-requests/<uuid:pk>/cancel",
        leave_views.LeaveCancelView.as_view(),
        name="hr-leave-cancel",
    ),
    path(
        "leave-requests/<uuid:pk>/proof",
        leave_views.LeaveProofView.as_view(),
        name="hr-leave-proof",
    ),
    path("closed-periods", leave_views.ClosedPeriodListView.as_view(), name="hr-closed-list"),
    path(
        "closed-periods/<uuid:pk>", leave_views.ClosedPeriodDetailView.as_view(), name="hr-closed"
    ),
    path("leave-balances", leave_views.LeaveBalanceListView.as_view(), name="hr-balance-list"),
    path(
        "leave-balances/<uuid:pk>", leave_views.LeaveBalanceDetailView.as_view(), name="hr-balance"
    ),
    path("leave-movements", leave_views.LeaveMovementView.as_view(), name="hr-movement-list"),
    path("absence-types", leave_views.AbsenceTypeListView.as_view(), name="hr-absence-type-list"),
    path(
        "absence-types/<uuid:pk>",
        leave_views.AbsenceTypeDetailView.as_view(),
        name="hr-absence-type",
    ),
    path("holidays", leave_views.HolidayListView.as_view(), name="hr-holiday-list"),
    path("holidays/<uuid:pk>", leave_views.HolidayDetailView.as_view(), name="hr-holiday"),
    path("me", own_views.OwnSpaceView.as_view(), name="hr-own"),
    path("me/week", own_views.OwnWeekView.as_view(), name="hr-own-week"),
    path("me/private", own_views.OwnPrivateView.as_view(), name="hr-own-private"),
    path("me/notices/<uuid:pk>/seen", own_views.OwnNoticeView.as_view(), name="hr-own-notice"),
    path("me/documents/<uuid:pk>", own_views.OwnDocumentView.as_view(), name="hr-own-document"),
    path("me/terms/<uuid:pk>/file", own_views.OwnTermsFileView.as_view(), name="hr-own-terms-file"),
    path("me/terms/<uuid:pk>/salary", own_views.OwnSalaryView.as_view(), name="hr-own-salary"),
    path("me/leave", own_leave_views.OwnLeaveView.as_view(), name="hr-own-leave"),
    path(
        "me/leave/preview",
        own_leave_views.OwnLeavePreviewView.as_view(),
        name="hr-own-leave-preview",
    ),
    path(
        "me/leave/<uuid:pk>/withdraw",
        own_leave_views.OwnLeaveWithdrawView.as_view(),
        name="hr-own-leave-withdraw",
    ),
    path(
        "me/leave/<uuid:pk>/accept",
        own_leave_views.OwnLeaveAcceptView.as_view(),
        name="hr-own-leave-accept",
    ),
    path("clock/pair", clock_views.ClockPairView.as_view(), name="hr-clock-pair"),
    path("clock", clock_views.ClockStateView.as_view(), name="hr-clock"),
    path("clock/person", clock_views.ClockPersonView.as_view(), name="hr-clock-person"),
    path("clock/code", clock_views.ClockChooseView.as_view(), name="hr-clock-choose"),
    path("clock/entries", clock_views.ClockPunchView.as_view(), name="hr-clock-punch"),
    path("clock/sync", clock_views.ClockSyncView.as_view(), name="hr-clock-sync"),
    path("clock-terminals", clock_views.ClockTerminalListView.as_view(), name="hr-terminal-list"),
    path(
        "clock-terminals/<uuid:pk>/code",
        clock_views.ClockTerminalCodeView.as_view(),
        name="hr-terminal-code",
    ),
    path(
        "clock-terminals/<uuid:pk>/revoke",
        clock_views.ClockTerminalRevokeView.as_view(),
        name="hr-terminal-revoke",
    ),
    path(
        "employees/<uuid:pk>/clock-code",
        clock_views.EmployeeClockCodeView.as_view(),
        name="hr-employee-clock-code",
    ),
    path("attendance/today", clock_views.AttendanceView.as_view(), name="hr-attendance"),
    path("timesheets", clock_views.TimesheetView.as_view(), name="hr-timesheet-list"),
    path("timesheets/hours", hours_views.WeekHoursView.as_view(), name="hr-timesheet-hours"),
    path("timesheets/rest-day", hours_views.RestDayView.as_view(), name="hr-timesheet-rest"),
    path(
        "timesheets/decide", clock_views.TimesheetDecisionView.as_view(), name="hr-timesheet-decide"
    ),
    path(
        "timesheets/validate",
        clock_views.TimesheetValidateView.as_view(),
        name="hr-timesheet-validate",
    ),
    path(
        "timesheets/maintain",
        clock_views.TimesheetMaintainView.as_view(),
        name="hr-timesheet-maintain",
    ),
    path("time-entries", clock_views.TimeCorrectionView.as_view(), name="hr-time-entry-list"),
    path("time-entries/as-planned", clock_views.AsPlannedView.as_view(), name="hr-time-as-planned"),
    path("me/timesheets", own_time_views.OwnTimeView.as_view(), name="hr-own-time"),
    path("me/timesheets/dispute", own_time_views.OwnDisputeView.as_view(), name="hr-own-dispute"),
    path("me/clock-code", own_time_views.OwnClockCodeView.as_view(), name="hr-own-clock-code"),
    path(
        "payroll-periods",
        payroll_views.PayrollPeriodListView.as_view(),
        name="hr-payroll-period-list",
    ),
    path(
        "payroll-periods/<uuid:pk>",
        payroll_views.PayrollPeriodDetailView.as_view(),
        name="hr-payroll-period",
    ),
    path(
        "payroll-periods/<uuid:pk>/items",
        payroll_views.PayrollPeriodItemView.as_view(),
        name="hr-payroll-period-items",
    ),
    path(
        "payroll-periods/<uuid:pk>/review",
        payroll_views.PayrollReviewView.as_view(),
        name="hr-payroll-review",
    ),
    path(
        "payroll-periods/<uuid:pk>/reopen",
        payroll_views.PayrollReopenView.as_view(),
        name="hr-payroll-reopen",
    ),
    path(
        "payroll-periods/<uuid:pk>/waive",
        payroll_views.PayrollWaiverView.as_view(),
        name="hr-payroll-waive",
    ),
    path(
        "payroll-periods/<uuid:pk>/close",
        payroll_views.PayrollCloseView.as_view(),
        name="hr-payroll-close",
    ),
    path(
        "payroll-periods/<uuid:pk>/export",
        payroll_views.PayrollExportView.as_view(),
        name="hr-payroll-export",
    ),
    path(
        "payroll-exports/<uuid:pk>/file",
        payroll_views.PayrollExportFileView.as_view(),
        name="hr-payroll-export-file",
    ),
    path("payroll-codes", payroll_views.PayrollCodeView.as_view(), name="hr-payroll-codes"),
    path(
        "payroll-rubrics",
        payroll_views.PayrollRubricListView.as_view(),
        name="hr-payroll-rubric-list",
    ),
    path(
        "payroll-rubrics/<uuid:pk>",
        payroll_views.PayrollRubricView.as_view(),
        name="hr-payroll-rubric",
    ),
    path(
        "payroll-items", payroll_views.PayrollEntryListView.as_view(), name="hr-payroll-item-list"
    ),
    path(
        "payroll-items/options",
        payroll_views.PayrollEntryOptionsView.as_view(),
        name="hr-payroll-item-options",
    ),
    path(
        "payroll-items/<uuid:pk>/decide",
        payroll_views.PayrollEntryDecideView.as_view(),
        name="hr-payroll-item-decide",
    ),
    path(
        "payroll-items/<uuid:pk>/stop",
        payroll_views.PayrollEntryStopView.as_view(),
        name="hr-payroll-item-stop",
    ),
    path(
        "payroll-items/<uuid:pk>/cancel",
        payroll_views.PayrollEntryCancelView.as_view(),
        name="hr-payroll-item-cancel",
    ),
    path(
        "payroll-items/<uuid:pk>/file",
        payroll_views.PayrollEntryFileView.as_view(),
        name="hr-payroll-item-file",
    ),
    path("trainings", training_views.TrainingListView.as_view(), name="hr-training-list"),
    path(
        "training-options", training_views.TrainingOptionsView.as_view(), name="hr-training-options"
    ),
    path("trainings/<uuid:pk>", training_views.TrainingDetailView.as_view(), name="hr-training"),
    path(
        "trainings/<uuid:pk>/requirements",
        training_views.TrainingRequirementsView.as_view(),
        name="hr-training-requirements",
    ),
    path(
        "training-sessions",
        training_views.TrainingSessionListView.as_view(),
        name="hr-training-session-list",
    ),
    path(
        "training-sessions/<uuid:pk>",
        training_views.TrainingSessionDetailView.as_view(),
        name="hr-training-session",
    ),
    path(
        "training-sessions/<uuid:pk>/hold",
        training_views.TrainingSessionHoldView.as_view(),
        name="hr-training-session-hold",
    ),
    path(
        "training-sessions/<uuid:pk>/cancel",
        training_views.TrainingSessionCancelView.as_view(),
        name="hr-training-session-cancel",
    ),
    path("skills-matrix", training_views.SkillsMatrixView.as_view(), name="hr-skills-matrix"),
    path(
        "employees/<uuid:pk>/certificates",
        training_views.CertificateListView.as_view(),
        name="hr-certificate-list",
    ),
    path(
        "certificates/<uuid:pk>/file",
        training_views.CertificateFileView.as_view(),
        name="hr-certificate-file",
    ),
    path(
        "certificates/<uuid:pk>/withdraw",
        training_views.CertificateWithdrawView.as_view(),
        name="hr-certificate-withdraw",
    ),
    path(
        "employees/<uuid:pk>/items", journey_views.IssuedItemListView.as_view(), name="hr-item-list"
    ),
    path(
        "employees/<uuid:pk>/items/receipt",
        journey_views.IssuedItemReceiptView.as_view(),
        name="hr-item-receipt",
    ),
    path(
        "items/<uuid:pk>/close", journey_views.IssuedItemCloseView.as_view(), name="hr-item-close"
    ),
    path(
        "contracts/<uuid:pk>/end-document",
        journey_views.ContractEndDocumentView.as_view(),
        name="hr-contract-end-document",
    ),
    path("journey-steps", journey_views.JourneyStepListView.as_view(), name="hr-journey-step-list"),
    path(
        "journey-steps/adopt",
        journey_views.JourneyAdoptView.as_view(),
        name="hr-journey-step-adopt",
    ),
    path(
        "journey-steps/<uuid:pk>",
        journey_views.JourneyStepDetailView.as_view(),
        name="hr-journey-step",
    ),
    path("journeys", journey_views.JourneyListView.as_view(), name="hr-journey-list"),
    path("journeys/<uuid:pk>", journey_views.JourneyDetailView.as_view(), name="hr-journey"),
    path(
        "journeys/<uuid:pk>/cancel",
        journey_views.JourneyCancelView.as_view(),
        name="hr-journey-cancel",
    ),
    path(
        "journeys/<uuid:pk>/complete",
        journey_views.JourneyCompleteView.as_view(),
        name="hr-journey-complete",
    ),
    path(
        "journeys/<uuid:pk>/tasks",
        journey_views.JourneyTaskListView.as_view(),
        name="hr-journey-task-list",
    ),
    path(
        "journey-tasks/<uuid:pk>", journey_views.JourneyTaskView.as_view(), name="hr-journey-task"
    ),
    path(
        "employees/<uuid:pk>/arrival",
        journey_views.ArrivalView.as_view(),
        name="hr-employee-arrival",
    ),
    path(
        "employees/<uuid:pk>/departure",
        journey_views.DepartureView.as_view(),
        name="hr-employee-departure",
    ),
    path("me/tasks/<uuid:pk>", own_views.OwnTaskView.as_view(), name="hr-own-task"),
    path(
        "me/certificates/<uuid:pk>/file",
        own_views.OwnCertificateFileView.as_view(),
        name="hr-own-certificate",
    ),
]
