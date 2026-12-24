# Architecture technique

Nodinno ERP est un ERP multi-organisations (multi-tenant) et modulaire pour groupes hôteliers.
Une seule base PostgreSQL héberge toutes les organisations clientes ; l'isolation est assurée
par la sécurité au niveau des lignes (RLS) de PostgreSQL, doublée d'un filtre applicatif.

Voir aussi : [DATABASE.md](DATABASE.md), [MODULES.md](MODULES.md), [DECISIONS.md](DECISIONS.md),
cahier des charges et spécifications dans [`specs/`](specs/).

## Pile technique

| Couche | Technologie |
|---|---|
| API | Python 3.15, Django 6.1, Django REST Framework, drf-spectacular (OpenAPI) |
| Base de données | PostgreSQL 19 (RLS forcée, extension `btree_gist`) |
| Temps réel | Django Channels (Daphne, ASGI), couche Redis |
| Tâches de fond | Celery (worker + beat), broker Redis |
| Cache | Redis (mémoire locale en mode sans Redis et en test) |
| Sécurité | Argon2 (mots de passe), TOTP `pyotp` (double authentification), Fernet `cryptography` (champs et fichiers chiffrés) |
| Documents | ReportLab (PDF) ; `phonenumbers` (téléphones E.164) |
| Interface | React 19, TypeScript 5.x, Vite, React Router, TanStack Query, Zustand, react-i18next, Tailwind CSS 4 |
| Qualité | ruff, pytest (backend) ; oxlint, vitest, `tsc` (frontend) ; GitHub Actions (`.github/workflows/ci.yml`) |

## Arborescence

```
nodinno-erp/
├── backend/
│   ├── config/            settings.py, settings_test.py, urls.py, asgi.py, celery
│   ├── apps/
│   │   ├── core/          CORE : tenant, identité, droits, établissements, modules,
│   │   │                  paramètres, numérotation, audit, temps réel, console, fichiers
│   │   ├── socle/         Socle partagé : clients, devises, taxes, factures, PDF
│   │   ├── pms/           PMS, la réception : parc, tarifs, réservations, planning, séjour, folio, ménage, clôture, agences, groupes, vigilance (lots P-L1 à P-L10)
│   │   ├── inventory/     Stock : articles, dépôts, mouvements, coût moyen, inventaire physique, rapports
│   │   ├── purchasing/    Achats : fournisseurs, coordonnées bancaires, articles fournis, prix convenus, commandes, réceptions
│   │   ├── accounting/    Comptabilité : dossier par société, plan de comptes, journaux, écritures, règles d'imputation, lettrage, frais et règlements, banque, taxes, analytique, états, exports et clôtures
│   │   ├── maintenance/   Maintenance : lieux, équipements, demandes d'intervention, ordres de travail
│   │   └── pos/           Point de vente : lieux, terminaux, carte, salle, commandes, préparation, PIN, additions, fin de service, rapports, chambre du client, remises, menus, à emporter, réservations de tables, hors ligne, recettes (V-L1 à V-L10)
│   ├── conftest.py        Fixtures pytest (organisations de test « alpha » et « beta »)
│   ├── schema.yml         Schéma OpenAPI versionné (généré)
│   └── requirements*.txt
├── frontend/
│   └── src/
│       ├── api/           client.ts (fetch + en-têtes + CSRF), schema.d.ts (généré)
│       ├── components/    ui.tsx (composants de base)
│       ├── features/      account, accounting, admin, auth, dashboard, live, maintenance, platform, pms, pos, settings, shell, socle
│       ├── i18n/fr.json   Tous les textes de l'interface
│       └── App.tsx        Routes
├── infra/
│   ├── docker-compose.yml PostgreSQL + Redis
│   ├── postgres/          init.sql (base + rôles), roles.sql (rôles sur une base existante)
│   ├── backup/            verifier_sauvegarde.py (restauration sur base vierge)
│   └── charge/            charge.py (mesure des temps de lecture)
└── docs/
    ├── specs/             Cahier des charges, spécifications des modules (.docx)
    └── decisions/         Décisions numérotées 0001 à 0010
```

## Organisation d'une application Django

Chaque application (`core`, `socle`, `pms`, `pos`) suit le même découpage :

- `models.py` : modèles ; toute table cliente hérite de `TenantModel`.
- `services/` : **toute la logique métier et toutes les écritures**. Les vues ne font que
  valider l'entrée, appeler un service et sérialiser la sortie.
- `*_views.py` / `views.py` : vues DRF, schéma documenté par `extend_schema`.
- `urls.py` : routes, montées dans `config/urls.py`.
- `manifest.py` : déclaration du module (permissions, menus, paramètres, numérotations).
- `migrations/` : une migration Django générée, suivie d'une migration SQL d'isolation
  (`00xx_isolation_*.py`).
- `tasks.py` : tâches Celery ; `tests/` : tests pytest.

## Routes de l'API

| Préfixe | Contenu | Base de vue |
|---|---|---|
| `/api/v1/` | CORE côté client (auth, me, organisation, utilisateurs, rôles, établissements…) | `TenantAPIView` |
| `/api/v1/platform/` | Console de l'équipe Nodinno | `PlatformAPIView` |
| `/api/v1/<module>/` | Routes d'un module (`socle`, `pms`, `pos`) ; la vue déclare `module = "<code>"` | `TenantAPIView` |
| `/api/v1/pms/public/…` | Page du client sans compte (pré-enregistrement), ouverte par un jeton | `PublicAPIView` |
| `/ws/v1/events?organisation=<id>` | WebSocket temps réel (une connexion par onglet) | `EventsConsumer` |

### Contexte d'une requête cliente

- En-tête `X-Organisation-Id` : obligatoire sur les routes clientes.
- En-tête `X-Establishment-Id` : obligatoire sur les routes de module.
- Point de vente seulement : `X-Terminal-Key` (appareil déclaré) et `X-Server-Token` (serveur identifié
  par PIN ; ses droits de salle remplacent ceux du compte connecté, `PosView.become_server`).
- `TenantAPIView.initial` vérifie, dans l'ordre (workflow 10.6 des spécifications CORE) :
  adhésion active, double authentification, inactivité de session, puis pour un module :
  hors périmètre → 404, module inactif → 403 `MODULE_INACTIF`, écriture en lecture seule →
  403 `MODULE_LECTURE_SEULE`, établissement non actif → 403 `ETABLISSEMENT_INACTIF`,
  permission manquante → 403 `PERMISSION_REFUSEE`.
- La vue déclare ses permissions par méthode : `required = {"GET": "invoice.view", ...}`.
- Le contexte (organisation, utilisateur) est posé dans la transaction par des GUC
  PostgreSQL : `app.organisation_id`, `app.user_id`, `app.platform` (console seulement),
  `app.lookup_*` (recherche d'identité avant connexion). Voir `apps/core/context.py`.
- Une ressource d'une autre organisation répond toujours 404, jamais 403.

### Erreurs

Format uniforme `{"code": "CODE_EN_MAJUSCULES", "message": "…"}`. Les refus métier lèvent
`Refused(message, code=...)` (`apps/core/errors_identity.py`, HTTP 409) ; un conflit de
version optimiste (`VersionConflict`) devient 409 `VERSION_DEPASSEE`.

## Temps réel et événements

- Table d'envoi (`core_outboxevent`) : l'événement est écrit dans la transaction de l'action
  (`services/events.emit`), puis diffusé par Celery après validation. Une action annulée
  n'émet rien. `celery beat` rediffuse chaque minute les événements restés en attente.
- Les messages WebSocket ne portent aucune donnée : l'écran recharge par l'API, qui revérifie
  les droits. L'accès est revérifié à chaque message (fermeture 4403 si révoqué).

### Événements métier

`core_domainevent` (et `core_eventdelivery`) : faits métier publiés dans leur transaction,
conservés, livrés aux lecteurs déclarés dans les manifestes jusqu'à accusé (décision 0014).
À ne pas confondre avec `core_outboxevent`, qui ne sert qu'à rafraîchir les écrans.

## Fichiers

`apps/core/services/files.py` : contenu chiffré (Fernet) sous `FILE_STORAGE_ROOT/<organisation>/`
(`backend/var/files` par défaut, non versionné), empreinte SHA-256 vérifiée à chaque lecture.

## Frontend

- `api/client.ts` : `request()` ajoute les en-têtes d'organisation et d'établissement et le
  jeton CSRF ; `ApiError` expose `code`, `message` et le corps complet. `throughGateway` laisse un module répondre
  sans réseau : `features/pos/offline` (décision 0055). `public/sw.js` rouvre l'application construite.
- `features/admin/api.ts` : hooks React Query `useOrgQuery`, `useHereQuery` (avec
  l'établissement actif), `useOrgMutation`, et `useOrganisation()` (contexte, `canHere`).
- Types générés depuis l'OpenAPI : `npm run gen:api` → `src/api/schema.d.ts`.
- Établissement actif gardé par onglet (`sessionStorage`), revérifié par le serveur.
- Menus et droits fournis par l'API (`/me/context`), mis à jour en direct par `features/live`.
- Habillage (0033) : jetons et cartes dans `index.css`, composants dans `components/`, cadre et menu dans
  `features/shell`, accueil dans `features/dashboard`.
- Le proxy Vite envoie `/api` et `/ws` vers `NODINNO_API` (défaut `127.0.0.1:8000`).

## Environnements d'exécution

| Mode | Activation | Effet |
|---|---|---|
| Normal | Docker (`infra/docker-compose.yml`) | PostgreSQL + Redis, worker Celery séparé |
| Sans Redis | `DJANGO_DEBUG=1 DJANGO_SANS_REDIS=1` | Cache mémoire, sessions en base, canal en mémoire, tâches exécutées sur place ; un seul serveur ; refusé hors debug |
| Test | `config/settings_test.py` (pytest) | Cache et canal en mémoire, Celery synchrone, fichiers dans un dossier temporaire |

Base par défaut : `nodinno_erp_db` (`POSTGRES_DB`). Comptes : `nodinno_owner` pour les
migrations (`DJANGO_DB_ROLE=owner`), `nodinno_app` pour l'application (sans `BYPASSRLS`).
Hors debug, `DJANGO_FIELD_ENCRYPTION_KEY`, `FRONTEND_URL` et `EMAIL_*` sont obligatoires.
Démarrage détaillé : [README](../README.md).
