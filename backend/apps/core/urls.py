from django.urls import path

from . import auth_views as auth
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
    path("organisation", views.OrganisationView.as_view(), name="organisation"),
    path("legal-entities", views.LegalEntityListView.as_view(), name="legal-entity-list"),
    path(
        "legal-entities/<uuid:pk>",
        views.LegalEntityDetailView.as_view(),
        name="legal-entity-detail",
    ),
]
