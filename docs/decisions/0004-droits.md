# 0004 — Permissions, rôles et droits effectifs (lot 3)

## Choix

- **Catalogue dans le code** (`apps/core/catalogue.py`), et non en tables `module`, `permission`,
  `permission_group`, `role_template` : un client ne les modifie pas, et les manifestes de module
  sont du code (RG-PER-01). Le registre des modules du lot 4 pourra le reprendre. Les tables
  clientes ne stockent que des codes. `platform_staff_permission` attendra la console plateforme.
- **Établissement minimal** (code, nom, entité juridique, parent) pour porter les périmètres.
  Création par `manage.py creer_etablissement` ; cycle de vie et écrans au lot 4.
- **Rôle Administrateur** : verrouillé, il reçoit tout le catalogue à la lecture, donc aussi les
  permissions ajoutées plus tard. Les autres rôles copiés n'en reçoivent pas automatiquement
  (RG-PER-04).
- **« A » de la matrice 9.4** : plafond 0. Le module métier demandera l'accord d'un responsable.
- **Version des droits** : `organisation.permissions_version` est un UUID renouvelé à chaque
  changement, et non un compteur : un numéro annulé par un `ROLLBACK` ne peut pas resservir
  une entrée de cache.

## Protection contre l'élévation de droits

On n'agit (affecter, retirer, suspendre, réinitialiser) que sur des droits qu'on détient
soi-même, sur le même périmètre. Sans cela, un directeur affecté à toute l'organisation pourrait
réinitialiser le mot de passe d'un administrateur et prendre son compte.

## Reste à faire

| Sujet | Lot |
|---|---|
| Module activé et statut de l'établissement dans le droit effectif | 4 (fait, décision 0005) |
| Mise à jour des écrans ouverts en moins de 5 s (RG-ROL-06) | 5 |
| Blocage réglable des cumuls à risque (aujourd'hui : signalement) | 5 |
| Alerte sur les refus répétés (RG-PER-07, seuls les refus sont journalisés) | 5 |
| Saisie de la validité d'une affectation à l'écran (l'API l'accepte) | à planifier |
| Recherche et filtres avancés, renvoi des rôles paginé | à planifier |
