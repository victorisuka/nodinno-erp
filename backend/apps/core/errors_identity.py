from rest_framework.exceptions import APIException


class InvalidCredentials(APIException):
    """Réponse unique : elle ne dit pas si le compte existe ou est verrouillé (RG-USR-08)."""

    status_code = 400
    default_code = "IDENTIFIANTS_INVALIDES"
    default_detail = "Identifiants invalides, ou compte temporairement verrouillé."


class InvalidCode(APIException):
    status_code = 400
    default_code = "CODE_INVALIDE"
    default_detail = "Code invalide ou expiré."


class InvalidLink(APIException):
    status_code = 404
    default_code = "LIEN_INVALIDE"
    default_detail = "Ce lien n'est plus valable. Demandez-en un nouveau."


class PasswordRequired(APIException):
    status_code = 403
    default_code = "MOT_DE_PASSE_A_CHANGER"
    default_detail = "Changez votre mot de passe provisoire pour continuer."


class Refused(APIException):
    status_code = 409
    default_code = "ACTION_REFUSEE"
    default_detail = "Action impossible."


class PermissionRefused(APIException):
    status_code = 403
    default_code = "PERMISSION_REFUSEE"
    default_detail = "Vous n'avez pas le droit d'effectuer cette action."


class MfaRequired(APIException):
    status_code = 403
    default_code = "MFA_REQUISE"
    default_detail = "Activez la double authentification dans votre profil pour continuer."


class ModuleInactive(APIException):
    status_code = 403
    default_code = "MODULE_INACTIF"
    default_detail = "Ce module n'est pas actif dans cet établissement."


class ModuleReadOnly(APIException):
    status_code = 403
    default_code = "MODULE_LECTURE_SEULE"
    default_detail = "Ce module est en lecture seule dans cet établissement."


class EstablishmentInactive(APIException):
    status_code = 403
    default_code = "ETABLISSEMENT_INACTIF"
    default_detail = "Cet établissement n'accepte pas cette action dans son statut actuel."


class SupportReadOnly(APIException):
    status_code = 403
    default_code = "SUPPORT_LECTURE_SEULE"
    default_detail = "Cet accès support est en lecture seule."


class SessionExpired(APIException):
    status_code = 401
    default_code = "SESSION_EXPIREE"
    default_detail = "Votre session a expiré après une période d'inactivité. Reconnectez-vous."
