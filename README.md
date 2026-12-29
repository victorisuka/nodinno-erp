# Nodinno ERP

Cahier des charges : `docs/specs/`. Décisions techniques : `docs/decisions/`.

## Démarrer (PowerShell, depuis la racine)

Prérequis : Python 3.15, Node 26, Docker Desktop démarré.

Services PostgreSQL et Redis. Si le port 5432 est déjà pris par un PostgreSQL local,
définir `$env:POSTGRES_PORT = "5433"` dans chaque terminal avant de continuer.

```powershell
docker compose -f infra/docker-compose.yml up -d
```

Deux comptes PostgreSQL : `nodinno_owner` migre, `nodinno_app` fait tourner l'application.
Si un volume Docker existe déjà d'une version précédente, le recréer avec
`docker compose -f infra/docker-compose.yml down -v` (efface les données de développement).

API :

```powershell
cd backend
py -3.15 -m venv .venv
.venv\Scripts\Activate.ps1
$env:AUTOBAHN_USE_NVX = "0"
pip install -r requirements-dev.txt
$env:DJANGO_DEBUG = "1"
$env:DJANGO_DB_ROLE = "owner"
python manage.py migrate
Remove-Item Env:DJANGO_DB_ROLE
python manage.py runserver
```

Interface, dans un second terminal : <http://localhost:5173>

```powershell
cd frontend
npm ci
npm run dev
```

Tâches de fond (Windows exige le pool `solo`), depuis `backend` :

```powershell
celery -A config worker --pool=solo -l info
```

### Poste sans Docker ni Redis

Avec un PostgreSQL local (base créée par `infra/postgres/init.sql`, ou comptes ajoutés à une
base existante par `infra/postgres/roles.sql`), le mode `DJANGO_SANS_REDIS` se passe de Redis
et du worker Celery : cache en mémoire, sessions en base, temps réel et tâches dans le serveur
lui-même. Un seul serveur à la fois ; refusé hors debug.

```powershell
cd backend
$env:DJANGO_DEBUG = "1"
$env:DJANGO_SANS_REDIS = "1"
.venv\Scripts\python manage.py runserver
```

Sans `py` ni `python` dans le PATH, appeler directement `.venv\Scripts\python`. Dans un terminal
bash (Git Bash, MSYS2), écrire les chemins avec `/` :
`DJANGO_DEBUG=1 DJANGO_SANS_REDIS=1 .venv/Scripts/python manage.py runserver`.

## Vérifier

Backend : `ruff check .`, `ruff format --check .`, `pytest`.
Frontend : `npm run lint`, `npm test`, `npm run build`.

Après un changement d'API : `python manage.py spectacular --file schema.yml --validate`
dans `backend`, puis `npm run gen:api` dans `frontend`.

## Créer un premier compte (développement)

Depuis `backend`, avec `DJANGO_DEBUG=1`. Sans SMTP, les e-mails s'affichent dans la console du
worker Celery, qui doit tourner pour que le lien d'invitation parte.

```powershell
python manage.py creer_organisation --code DEMO --nom "Groupe Démo" --pays CD --fuseau Africa/Kinshasa --devise USD --contact "Contact" --email contact@example.test --telephone "+243000000000"
python manage.py souscrire_module --organisation DEMO --module pms
python manage.py creer_etablissement --organisation DEMO --code KIN --nom "Hôtel Kinshasa" --adresse "Kinshasa"
python manage.py creer_utilisateur --organisation DEMO --prenom Marie --nom Test --email marie@example.test --role administrateur_organisation
python manage.py creer_utilisateur --organisation DEMO --prenom Jean --nom Test --identifiant jean.test --role receptionniste --etablissement KIN
```

Un administrateur doit activer la double authentification (dans « Mon profil »)
avant d'accéder à l'administration. Une organisation créée avant le lot 3 n'a pas de rôles :
repartir d'une base vide.

L'établissement est créé en brouillon. L'administrateur active ensuite ses modules et le met en
service depuis l'écran Établissements. Le temps réel (menus et droits mis à jour sans
recharger) passe par le worker Celery : il doit tourner, avec Redis, pour que les écrans
ouverts soient prévenus.

Hors debug, définir aussi `DJANGO_FIELD_ENCRYPTION_KEY`, `FRONTEND_URL` et les variables `EMAIL_*`.
Les campagnes ont leur propre serveur : `CAMPAIGN_EMAIL_HOST`, `_PORT`, `_HOST_USER`, `_HOST_PASSWORD`, puis `CAMPAIGN_SPF`,
`CAMPAIGN_MESSAGES_PER_MINUTE` et `MESSAGING_WEBHOOK_SECRET` (retours du prestataire). `DNS_SERVERS` est facultatif.
`SMS_PROVIDER` vide ferme les SMS ; `simulation`, valeur par défaut en debug, les écrit dans la console.

## Console Nodinno et recette

Premier membre de l'équipe Nodinno (droits complets ; il changera son mot de passe provisoire
et activera la double authentification avant d'ouvrir `/console`) :

```powershell
python manage.py creer_personnel_plateforme --email prenom@nodinno.example --prenom Prénom --nom Nom
```

Relance périodique des événements temps réel restés en attente :

```powershell
celery -A config beat -l info
```

Vérifier qu'une sauvegarde se restaure sur une base vierge, puis mesurer les temps de lecture
(décision 0007) :

```powershell
python ..\infra\backup\verifier_sauvegarde.py --base nodinno_erp_db --port 5432 --utilisateur postgres
```

```powershell
python ..\infra\charge\charge.py --url http://127.0.0.1:8000 --organisation DEMO --identifiant admin --mot-de-passe "..." --clients 10 --requetes 500
```

