# 0007 — Console plateforme, accès support et recette (lot 6)

## Choix

- **Console séparée** : routes `/api/v1/platform/`, sans en-tête d'organisation, base
  `PlatformAPIView`. Pour qui n'est pas du personnel Nodinno, elles n'existent pas (404).
  Double authentification obligatoire. Les droits du personnel (`platform_staff_permission`)
  forment un catalogue à part, qu'aucun rôle client ne peut contenir. Écrans sous `/console`.
- **Drapeau `app.platform`** : posé pour la seule transaction d'une requête de console, après
  contrôle des droits. Il ouvre les organisations, adhésions, identités, accès support et l'audit
  propre à la plateforme ; il n'ouvre aucune table métier (un test le vérifie).
- **Double audit** : une action de la console sur une organisation est inscrite dans l'audit de
  la plateforme et dans celui du client.
- **Accès support** : demandé depuis la console (motif, lecture ou écriture, 1 à 24 h), notifié
  aux administrateurs, accordé ou refusé par eux, retirable à tout moment. Pendant l'accès, le
  technicien a les droits d'un administrateur (lecture seule si l'accès l'est), jamais celui de
  s'accorder un accès. Chaque action porte `support_access_id` dans l'audit, qui affiche
  « Équipe Nodinno (accès support) ». Un bandeau reste affiché. Expiré ou retiré : 404.
- **Coupures en direct** : suspension ou résiliation d'une organisation, désactivation d'une
  identité, retrait d'un accès support émettent un événement ; la connexion temps réel revérifie
  l'accès et se ferme.
- **Journal d'audit (E27)** : réservé à qui a `audit.view` sur toute l'organisation. Export CSV
  synchrone plafonné à 10 000 lignes ; la tâche de fond viendra avec le stockage de fichiers.
- **Relance des événements** : `celery -A config beat` rediffuse chaque minute les événements
  restés en attente.
- **Sécurité** : HSTS, cookies SameSite, `X-Frame-Options: DENY`, `nosniff`, politique de
  référent ; les deux audits manquants (archivage de rôle, mot de passe provisoire) ont
  maintenant leur avant et après.

## Recette (critères 15.2)

| Critère | Preuve | Résultat |
|---|---|---|
| 404 sur chaque objet d'une autre organisation | `test_cross_access` (toutes les routes) | OK |
| SQL sans contexte : aucune ligne cliente | `test_isolation` | OK |
| Deux rôles, deux établissements | `test_rights` | OK |
| Un Directeur n'attribue pas Administrateur | `test_rights` | OK |
| Dernier administrateur non suspendable | `test_rights` | OK |
| Module inactif : menus masqués, MODULE_INACTIF | `test_establishments`, navigateur (lot 4) | OK |
| Achats exige Stock | `test_establishments`, navigateur (lot 4) | OK |
| Suspension coupe les écrans en moins de 5 s | `test_live`, `test_recette` ; 620 ms mesurés (lot 5) | OK |
| Compte local : mot de passe changé à la 1re connexion | `test_identity`, navigateur (lot 2) | OK |
| Action sensible auditée avec avant et après | `test_recette` (chaque permission sensible) | OK |
| Sauvegarde restaurée sur une base vierge | `infra/backup/verifier_sauvegarde.py` : 28 tables, 276 lignes identiques, 4,8 s | OK (local) |

`test_recette.py` échoue si une preuve disparaît.

## Mesures de charge (non concluantes)

`infra/charge/charge.py`, 500 lectures, serveur de développement (un seul processus, DEBUG,
Windows, base sur le même poste) :

| Clients | Médiane | 95e centile | Débit |
|---|---|---|---|
| 1 | 72 ms | 197 ms | 12 req/s |
| 10 | 247 ms | 318 ms | 39 req/s |

À 10 clients, l'attente vient surtout de la file d'un processus unique. La cible (95 % sous
300 ms) reste à vérifier sur l'hébergement réel, avec plusieurs processus. Environ dix requêtes
SQL utiles par lecture ; la liste des rôles en faisait une par rôle, c'est corrigé.

## Reste à faire

| Sujet | Quand |
|---|---|
| Export d'audit en tâche de fond, stockage de fichiers | avec `stored_file` |
| Test de charge sur l'hébergement cible ; test d'intrusion externe | avant la mise en service |
| CI GitHub et conteneurs : jamais exécutés dans cette session | à vérifier |

## Compléments après le lot 6

- **Sessions (E08)** : chaque connexion est suivie dans `core_usersession` (empreinte de la clé,
  appareil, adresse, dernière activité). La personne ferme une de ses sessions depuis son
  profil ; un administrateur (`session.view`, `session.revoke`) ferme toutes celles d'un membre,
  dans toutes ses organisations puisque l'identité est commune. Une session révoquée est refusée
  à la requête suivante et la connexion temps réel se ferme (`session.revoked`).
- **Délai d'inactivité par organisation** : `security.session_timeout_minutes` est appliqué à
  chaque requête d'organisation (valeur de l'établissement si l'en-tête est présent). Au-delà,
  la session est fermée (401 `SESSION_EXPIREE`). Le cookie garde sa durée maximale de 60 minutes.
- **Tentatives de connexion** : le verrouillage suit la valeur la plus stricte
  de `security.max_login_attempts` parmi les organisations de la personne.
