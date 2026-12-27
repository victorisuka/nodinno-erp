"""Routes des ressources humaines (spécifications RH, section 13.1)."""

from django.urls import path

from . import config_views, contract_views, social_views, views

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
]
