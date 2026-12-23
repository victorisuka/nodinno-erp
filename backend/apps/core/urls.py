from django.urls import path

from . import admin_views as admin
from . import approval_views as accords
from . import audit_views as journal
from . import auth_views as auth
from . import establishment_views as places
from . import settings_views as config
from . import views

urlpatterns = [
    path("health/", views.HealthView.as_view(), name="health"),
    path("auth/csrf", auth.CsrfView.as_view(), name="auth-csrf"),
    path("auth/login", auth.LoginView.as_view(), name="auth-login"),
    path("auth/mfa/verify", auth.MfaVerifyView.as_view(), name="auth-mfa-verify"),
    path("auth/logout", auth.LogoutView.as_view(), name="auth-logout"),
    path("auth/password/forgot", auth.ForgotPasswordView.as_view(), name="auth-password-forgot"),
    path("auth/password/reset", auth.ResetPasswordView.as_view(), name="auth-password-reset"),
    path("auth/password/change", auth.ChangePasswordView.as_view(), name="auth-password-change"),
    path("auth/invitations/<str:token>", auth.InvitationView.as_view(), name="auth-invitation"),
    path("me", auth.MeView.as_view(), name="me"),
    path("me/mfa", auth.MfaView.as_view(), name="me-mfa"),
    path("me/sessions", auth.MySessionsView.as_view(), name="me-sessions"),
    path("me/sessions/<uuid:pk>", auth.MySessionView.as_view(), name="me-session"),
    path("users/<uuid:pk>/sessions", admin.UserSessionsView.as_view(), name="user-sessions"),
    path(
        "users/<uuid:pk>/sessions/revoke",
        admin.RevokeUserSessionsView.as_view(),
        name="user-sessions-revoke",
    ),
    path("me/context", admin.ContextView.as_view(), name="me-context"),
    path("users", admin.UserListView.as_view(), name="user-list"),
    path("users/<uuid:pk>", admin.UserDetailView.as_view(), name="user-detail"),
    path("users/<uuid:pk>/suspend", admin.SuspendUserView.as_view(), name="user-suspend"),
    path("users/<uuid:pk>/reactivate", admin.ReactivateUserView.as_view(), name="user-reactivate"),
    path("users/<uuid:pk>/revoke", admin.RevokeUserView.as_view(), name="user-revoke"),
    path(
        "users/<uuid:pk>/resend-invitation",
        admin.ResendInvitationView.as_view(),
        name="user-resend",
    ),
    path(
        "users/<uuid:pk>/reset-password",
        admin.ResetUserPasswordView.as_view(),
        name="user-reset-password",
    ),
    path(
        "users/<uuid:pk>/effective-permissions",
        admin.EffectivePermissionsView.as_view(),
        name="user-effective",
    ),
    path(
        "users/<uuid:pk>/role-assignments",
        admin.UserAssignmentsView.as_view(),
        name="user-assignments",
    ),
    path(
        "role-assignments/<uuid:pk>", admin.AssignmentDetailView.as_view(), name="assignment-detail"
    ),
    path("roles", admin.RoleListView.as_view(), name="role-list"),
    path("roles/assignable", admin.AssignableRolesView.as_view(), name="role-assignable"),
    path("roles/<uuid:pk>", admin.RoleDetailView.as_view(), name="role-detail"),
    path("roles/<uuid:pk>/impact", admin.RoleImpactView.as_view(), name="role-impact"),
    path("roles/<uuid:pk>/archive", admin.RoleArchiveView.as_view(), name="role-archive"),
    path("permissions", admin.PermissionCatalogueView.as_view(), name="permission-list"),
    path("permission-groups", admin.PermissionGroupView.as_view(), name="permission-group-list"),
    path("organisation", views.OrganisationView.as_view(), name="organisation"),
    path("legal-entities", views.LegalEntityListView.as_view(), name="legal-entity-list"),
    path(
        "legal-entities/<uuid:pk>",
        views.LegalEntityDetailView.as_view(),
        name="legal-entity-detail",
    ),
    path("organisation/setup-status", places.SetupStatusView.as_view(), name="setup-status"),
    path("establishments", places.EstablishmentListView.as_view(), name="establishment-list"),
    path(
        "establishments/<uuid:pk>",
        places.EstablishmentDetailView.as_view(),
        name="establishment-detail",
    ),
    path(
        "establishments/<uuid:pk>/logo",
        places.EstablishmentLogoView.as_view(),
        name="establishment-logo",
    ),
    path(
        "establishments/<uuid:pk>/activate",
        places.ActivateEstablishmentView.as_view(),
        name="establishment-activate",
    ),
    path(
        "establishments/<uuid:pk>/suspend",
        places.SuspendEstablishmentView.as_view(),
        name="establishment-suspend",
    ),
    path(
        "establishments/<uuid:pk>/closure-check",
        places.ClosureCheckView.as_view(),
        name="establishment-closure-check",
    ),
    path(
        "establishments/<uuid:pk>/close",
        places.CloseEstablishmentView.as_view(),
        name="establishment-close",
    ),
    path("modules", places.ModuleCatalogueView.as_view(), name="module-list"),
    path(
        "establishments/<uuid:pk>/modules",
        places.EstablishmentModulesView.as_view(),
        name="establishment-modules",
    ),
    path(
        "establishments/<uuid:pk>/modules/<slug:code>/check",
        places.ModuleCheckView.as_view(),
        name="module-check",
    ),
    path(
        "establishments/<uuid:pk>/modules/<slug:code>/activate",
        places.ActivateModuleView.as_view(),
        name="module-activate",
    ),
    path(
        "establishments/<uuid:pk>/modules/<slug:code>/read-only",
        places.ReadOnlyModuleView.as_view(),
        name="module-read-only",
    ),
    path(
        "establishments/<uuid:pk>/modules/<slug:code>/deactivate",
        places.DeactivateModuleView.as_view(),
        name="module-deactivate",
    ),
    path(
        "legal-entities/<uuid:pk>/archive",
        views.LegalEntityArchiveView.as_view(),
        name="legal-entity-archive",
    ),
    path("me/notifications", config.NotificationListView.as_view(), name="me-notifications"),
    path(
        "me/notifications/read", config.NotificationReadView.as_view(), name="me-notifications-read"
    ),
    path(
        "settings/organisation",
        config.OrganisationSettingsView.as_view(),
        name="settings-organisation",
    ),
    path(
        "settings/establishments/<uuid:pk>",
        config.EstablishmentSettingsView.as_view(),
        name="settings-establishment",
    ),
    path(
        "establishments/<uuid:pk>/sequences",
        config.SequencesView.as_view(),
        name="establishment-sequences",
    ),
    path("approvals", accords.ApprovalInboxView.as_view(), name="approval-list"),
    path(
        "approvals/<uuid:pk>/decide", accords.ApprovalDecideView.as_view(), name="approval-decide"
    ),
    path("approval-policies", accords.ApprovalPolicyListView.as_view(), name="approval-policies"),
    path(
        "approval-policies/<slug:kind>",
        accords.ApprovalPolicyView.as_view(),
        name="approval-policy",
    ),
    path(
        "approval-delegations",
        accords.ApprovalDelegationListView.as_view(),
        name="approval-delegations",
    ),
    path(
        "approval-delegations/<uuid:pk>/revoke",
        accords.ApprovalDelegationRevokeView.as_view(),
        name="approval-delegation-revoke",
    ),
    path("audit-logs", journal.AuditListView.as_view(), name="audit-list"),
    path("audit-logs/exports", journal.AuditExportView.as_view(), name="audit-export"),
    path("audit-logs/<uuid:pk>", journal.AuditDetailView.as_view(), name="audit-detail"),
    path("events", journal.DomainEventListView.as_view(), name="event-list"),
    path("events/<uuid:pk>", journal.DomainEventDetailView.as_view(), name="event-detail"),
    path("support-access", journal.SupportAccessListView.as_view(), name="support-list"),
    path(
        "support-access/<uuid:pk>/grant", journal.SupportGrantView.as_view(), name="support-grant"
    ),
    path(
        "support-access/<uuid:pk>/revoke",
        journal.SupportRevokeView.as_view(),
        name="support-revoke",
    ),
]
