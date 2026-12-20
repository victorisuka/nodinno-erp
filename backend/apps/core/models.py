from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Modèle utilisateur propre au projet, à compléter selon les spécifications du CORE.

    Déclaré dès la première migration : Django permet difficilement d'en changer ensuite.
    """
