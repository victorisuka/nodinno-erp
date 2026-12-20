from .models import Note

# Une note qui commence par ce signe bloque la désactivation : simule une caisse ouverte.
PIN = "!"


def create_welcome_note(establishment_id):
    """Données par défaut ; rejouée sans doublon à chaque réactivation."""
    if not Note.objects.filter(establishment_id=establishment_id, is_welcome=True).exists():
        Note.objects.create(
            establishment_id=establishment_id,
            text="Bienvenue dans le module de démonstration.",
            is_welcome=True,
        )


def pinned_notes(establishment_id):
    return list(
        Note.objects.filter(establishment_id=establishment_id, text__startswith=PIN).values_list(
            "text", flat=True
        )
    )
