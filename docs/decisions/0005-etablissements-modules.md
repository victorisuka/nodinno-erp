# 0005 — Établissements et modules (lot 4)

## Choix

- **Manifestes** (`apps/core/manifest.py`) : code, version, dépendances obligatoires et
  facultatives, types d'établissement compatibles, types proposés, permissions, menus, et deux
  fonctions : `initialise` (données par défaut, rejouable) et `blockers` (opérations en cours).
  Les modules pas encore développés sont déclarés dans `catalogue.py` ; un module livré comme
  application Django fournit son `manifest.py`, lu au démarrage. Le démarrage échoue sur un
  doublon de module ou de permission, une dépendance inconnue ou un cycle (RG-PER-02, RG-MOD-08).
- **Module fictif `demo`** (`apps/demo`), en statut beta : il prouve l'activation, la
  désactivation et la conservation des données. Il n'apparaît qu'aux organisations que la
  plateforme y abonne. À retirer quand le PMS sera livré.
- **Préfixe et en-tête** : les routes d'un module vivent sous `/api/v1/<module>/` et déclarent
  `module = "<code>"`. L'en-tête `X-Establishment-Id` devient alors obligatoire. Contrôles dans
  l'ordre du workflow 10.6 : hors périmètre 404, module inactif 403 `MODULE_INACTIF`, écriture en
  lecture seule 403 `MODULE_LECTURE_SEULE`, statut de l'établissement 403
  `ETABLISSEMENT_INACTIF`, puis permission 403 `PERMISSION_REFUSEE`. Le test d'inventaire
  vérifie que chaque route de module déclare des permissions de ce module, sous son préfixe.
- **Droit détenu, droit effectif** : la délégation et le contrôle d'élévation portent sur les
  droits détenus par les rôles (`rights`) ; l'accès utilise le droit effectif, qui ajoute
  l'état du module et de l'établissement (`modules.allows`, RG-MOD-06). Une désactivation ne
  retire donc aucune affectation (RG-MOD-05).
- **Statut de l'établissement** : brouillon, aucune saisie métier ; suspendu ou fermé,
  consultation et export seulement. Les écrans du CORE restent utilisables pour configurer.
- **Socle partagé** (`invoice.*`) : actif dès qu'un module qui facture (PMS, POS, Événements,
  Blanchisserie) est actif dans l'établissement.
- **Fin de souscription** : l'état est calculé à la lecture. `ends_on` est le dernier jour
  inclus ; ensuite 30 jours de lecture seule, puis inactif, sans tâche planifiée.
- **Activation synchrone** : `initialise` s'exécute dans la transaction ; en cas d'échec, tout
  est annulé et le module reste inactif (`ECHEC_ACTIVATION`). L'état `en_activation` existe pour
  une future initialisation longue confiée à Celery.
- **Désactivation en deux temps** : actif, puis lecture seule, puis inactif ; refusée si un
  module actif en dépend (RG-MOD-03) ou si le module signale des opérations en cours (RG-MOD-04).
- **Champs figés après le brouillon** : code, type et entité juridique. Le changement daté
  d'entité (RG-ENT-02) et le gel du code à la première pièce (RG-ETB-01) attendront la
  numérotation. Ces champs, avec le rattachement, exigent `establishment.create`.
- **Organisation active** quand elle a une entité, un établissement en service, un module actif
  et un administrateur (RG-ORG-02), vérifié à chaque mise en service.
- **Établissement actif côté navigateur** : gardé par onglet dans `sessionStorage`, envoyé dans
  l'en-tête ; le serveur le revérifie à chaque appel.
- **Souscriptions** : commande `souscrire_module` en attendant la console plateforme (lot 6).

## Reste à faire

| Sujet | Lot |
|---|---|
| Menus et droits mis à jour en direct (Channels) | 5 |
| Séquences de numérotation créées avec l'établissement | 5 |
| Événements `etablissement.active` et `module.state_changed` (table d'envoi) | 5 |
| Console plateforme : souscriptions, limites | 6 |
| Changement daté d'entité juridique, gel du code à la première pièce | avec la numérotation |
| Fiche établissement : onglets équipe, paramètres, numérotation | 5 |
| Droits effectifs (E22) qui signalent les modules inactifs | à planifier |
