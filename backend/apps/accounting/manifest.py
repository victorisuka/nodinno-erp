"""Manifeste de la comptabilité (spécifications, section 18.1).

Une permission se donne par établissement, comme partout. Un dossier couvre toute la société :
ce qui le modifie exige donc le droit dans chacun de ses établissements (décision 0070, K9).
"""

from apps.core.manifest import ESTABLISHMENT, Manifest, Menu, declare

ACCOUNTING = "accounting"

MANIFEST = Manifest(
    code=ACCOUNTING,
    name="Comptabilité",
    version="0.1.0",
    permissions=(
        *declare(ACCOUNTING, ESTABLISHMENT, "ledger", "manage", ("manage",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "account", "view create edit archive"),
        *declare(ACCOUNTING, ESTABLISHMENT, "journal", "manage"),
        *declare(ACCOUNTING, ESTABLISHMENT, "period", "view close reopen", ("reopen",)),
    ),
    menus=(
        Menu("menu.accounting.ledger", "/comptabilite", "account.view", 10),
        Menu("menu.accounting.accounts", "/plan-comptable", "account.view", 20),
        Menu("menu.accounting.journals", "/journaux-comptables", "account.view", 30),
        Menu("menu.accounting.periods", "/exercices", "period.view", 40),
    ),
)
