import hashlib
import secrets


def new_token() -> tuple[str, str]:
    """Renvoie le jeton à transmettre et l'empreinte à conserver."""
    token = secrets.token_urlsafe(32)
    return token, digest(token)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
