# Nodinno ERP — instructions du projet

ERP multi-organisations et modulaire pour groupes hôteliers (pays de lancement : RDC).
Django + DRF + PostgreSQL (RLS) en `backend/`, React + TypeScript en `frontend/`.

Documentation détaillée :
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) : pile, arborescence, routes, contexte de requête
- [docs/DATABASE.md](docs/DATABASE.md) : tables, relations, isolation, migrations
- [docs/MODULES.md](docs/MODULES.md) : CORE, Socle partagé, modules, dépendances, état des lots
- [docs/DECISIONS.md](docs/DECISIONS.md) : registre des décisions (détail dans `docs/decisions/`)
- Spécifications : `docs/specs/` (cahier des charges, CORE, Socle, PMS, point de vente, achats, comptabilité, phase 6 : maintenance, blanchisserie et événements, ressources humaines, relation client) — démarrage : `README.md`

## Langue et collaboration

- Répondre à l'utilisateur **en français**. Code, codes de permission et routes en anglais
  (décision A1) ; textes visibles, messages d'erreur, docstrings et commentaires en français.
- Commiter seulement sur demande ; pousser seulement sur « Pousser main ». Message de commit
  en français, à l'infinitif (« Ajouter le lot L3 du Socle partagé : … »).
- Ne jamais demander ni saisir les mots de passe de l'utilisateur. Ne pas arrêter les
  serveurs qu'il a lancés (ports 8000 et 5173).
- Une décision structurante → nouveau fichier `docs/decisions/00NN-<sujet>.md` + ligne dans
  `docs/DECISIONS.md`. Mettre à jour `MODULES.md` et `DATABASE.md` à chaque lot.

## Règles architecturales (non négociables)

- **Le CORE n'importe jamais un module** (`apps/core` hors tests ; testé).
- **Table cliente** : hériter de `TenantModel`, contrainte unique `(organisation, id)`,
  migration d'isolation avec `apps/core/sql.isolation()` et `sql.composite()` pour chaque
  clé étrangère vers une autre table cliente.
- **Route cliente** : hériter de `TenantAPIView` (`SocleView` dans le Socle), déclarer
  `required = {"GET": "<perm>", ...}` ; route de module : `module = "<code>"` et préfixe
  `/api/v1/<code>/`. L'inscrire dans `apps/core/tests/test_cross_access.py`.
- **Logique dans `services/`**, dans une transaction ; les vues valident, appellent, sérialisent.
- **Catalogue dans le code** : permissions, menus, paramètres, numérotations dans
  `manifest.py` / `catalogue.py`. Un code publié ne change plus. Changement de rôles modèles
  → incrémenter `TEMPLATE_VERSION`.
- Montants en `Decimal`, renvoyés en texte à la précision de la devise. Taxes via
  `socle/services/taxes.calculate`, numéros via `core/services/sequences`.
- Pièce fiscale émise immuable ; ne jamais inventer un taux, une taxe ou une mention légale.
- Refus métier : `Refused("message", code="CODE_MAJUSCULES")` ; objet d'une autre
  organisation : 404. Action sensible : `audit.record` avec avant/après, sans valeur sensible.
- Frontend : aucun texte en dur (tout dans `src/i18n/fr.json`) ; appels via les hooks de
  `features/admin/api.ts` ; types générés, jamais écrits à la main.

## Commandes (bash, depuis `backend/` ; pas de `python` dans le PATH)

```bash
.venv/Scripts/ruff check . && .venv/Scripts/ruff format --check .
DJANGO_DEBUG=1 .venv/Scripts/python -m pytest -q
DJANGO_DEBUG=1 .venv/Scripts/python manage.py makemigrations --check --dry-run
DJANGO_DEBUG=1 DJANGO_DB_ROLE=owner .venv/Scripts/python manage.py migrate
DJANGO_DEBUG=1 .venv/Scripts/python manage.py spectacular --file schema.yml --validate
DJANGO_DEBUG=1 DJANGO_SANS_REDIS=1 .venv/Scripts/python manage.py runserver
```

Frontend (`frontend/`) : `npm run gen:api` après tout changement d'API, puis `npm run lint`,
`npm test`, `npm run build`. Le schéma OpenAPI et `schema.d.ts` sont versionnés (vérifiés en CI).

Un lot est terminé quand : ruff, pytest complet, `makemigrations --check`, spectacular sans
avertissement, lint/tests/build frontend passent, et l'écran a été essayé dans le navigateur.
