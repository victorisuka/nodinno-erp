from apps.core.services import parameters, sequences

from .models import Note

# Une note qui commence par ce signe bloque la désactivation : simule une caisse ouverte.
PIN = "!"


def create_welcome_note(establishment_id):
    """Données par défaut ; rejouée sans doublon à chaque réactivation."""
    if not Note.objects.filter(establishment_id=establishment_id, is_welcome=True).exists():
        add_note(
            establishment_id,
            parameters.get("demo.welcome_text", establishment_id),
            is_welcome=True,
        )


def add_note(establishment_id, text, *, is_welcome=False):
    number = sequences.next_number(establishment_id, "demo_note")
    return Note.objects.create(
        establishment_id=establishment_id, number=number, text=text, is_welcome=is_welcome
    )


def pinned_notes(establishment_id):
    return list(
        Note.objects.filter(establishment_id=establishment_id, text__startswith=PIN).values_list(
            "text", flat=True
        )
    )
