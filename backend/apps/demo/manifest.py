"""Module fictif : il prouve l'activation, la désactivation et la conservation des données.

Il n'est proposé qu'aux organisations que la plateforme y abonne. À retirer quand le premier
vrai module (PMS) sera livré.
"""

from apps.core.manifest import ESTABLISHMENT, Manifest, Menu, declare


def initialise(establishment_id):
    from .services import create_welcome_note

    create_welcome_note(establishment_id)


def blockers(establishment_id):
    from .services import pinned_notes

    return [f"note épinglée « {text} »" for text in pinned_notes(establishment_id)]


MANIFEST = Manifest(
    code="demo",
    name="Démonstration",
    version="0.1.0",
    status="beta",
    permissions=declare("demo", ESTABLISHMENT, "demo_note", "view create"),
    menus=(Menu("menu.demo.notes", "/demo", "demo_note.view"),),
    initialise=initialise,
    blockers=blockers,
)
