"""Routes des ressources humaines (spécifications RH, section 13.1)."""

from django.urls import path

from . import config_views, views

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
]
