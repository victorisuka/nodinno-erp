# 0096 — Ressources humaines : contrats, avenants, échéances, documents et profil social (lot HR-L2)

Spécifications Ressources humaines, sections 3.3 à 3.5, 10.3, 12.3, 14 et 15.3. Suite de la décision 0095.

## Contrat

- Un contrat lie un salarié à une **société**. Il se corrige en préparation ; **signé, il est figé par la base** (`contract_frozen`).
- Ensuite, seuls changent : un avenant, une suspension, une fin. Un contrat abandonné reste au dossier.
- Deux contrats signés avec la même société ne se chevauchent pas (exclusion `hr_contract_once`), sauf accord motivé.
- Un nouveau terme n'est pas un avenant : c'est un nouveau contrat, rattaché au précédent (`renews`).
- « Signé, à venir » n'est pas un état stocké : c'est un contrat signé dont le premier jour n'est pas arrivé.
- La version signée peut suivre. Elle se joint une seule fois et ne se remplace pas ; tant qu'elle manque, les échéances la réclament.

## Avenant

- Il change la fonction, la catégorie, la durée du travail ou le salaire, à partir d'une date postérieure aux conditions précédentes.
- Un seul en préparation à la fois. L'ancienne version reste lisible (`contractversion_frozen`).

## Contrôles avant signature

- Les règles viennent du **profil social validé**, à la date de signature. **Une règle absente n'est jamais supposée** : l'écran dit que
  rien n'a été contrôlé, et signer demande un motif, gardé avec le contrat.
- Une durée ou un nombre de contrats dépassé demande aussi un motif. Un âge insuffisant ou un essai trop long **ne se passe pas outre**.
- Le permis de travail exigé et absent, ou expiré, interdit la signature.

## Profil social

- Règles : âge minimal, durée de l'essai, durée maximale d'un contrat à durée déterminée (avec ou sans séparation de famille), nombre de
  contrats, nombre de renouvellements. Il est **vide à la livraison**.
- Pour la RDC, quatre valeurs relevées (24 mois, 12 mois, 2 contrats, 1 renouvellement) sont proposées avec leur source, une source
  **secondaire** à vérifier. L'âge minimal et l'essai n'ont aucune proposition.
- Une règle validée garde sa valeur, sa source, sa date et le nom de qui l'a validée ; elle se retire, elle ne se corrige pas.
- Le pays est celui de l'organisation : une société n'a pas encore le sien.

## Salaire et documents

- Le salaire est chiffré et masqué. L'afficher demande `employment_contract.view_salary` et se note au journal.
- La version signée contient le salaire : l'ouvrir demande le même droit.
- Diplômes, attestations et « autre » se lisent avec `employment_contract.view` ; identité, permis, affiliation et discipline avec
  `employee.view_private`. Chaque ouverture est notée. **Aucune catégorie médicale** (R6).
- L'ERP ne fournit **aucun texte de contrat** : le responsable RH écrit ses modèles, l'ERP remplit les champs.

## Suspension et fin

- Une suspension ne demande aucun motif, car il peut être médical.
- Une fin s'annonce à l'avance et peut se retirer avant ce jour. Le contrat s'arrête seul à son terme ou à la fin annoncée.
- Le préavis n'est pas calculé. Un dossier ne s'archive pas tant qu'un contrat est en cours.

## Affectation et mise à disposition

- Une affectation dans une autre société que l'employeur doit être déclarée « mise à disposition ». Sans contrat signé, rien n'est exigé.
- À la signature, les affectations existantes se rattachent au contrat ; celles d'une autre société deviennent des mises à disposition.

## Échéances

- Fins d'essai, termes, pièces qui expirent ; puis ce qui manque : version signée, contrat.
- Trois alertes, à 60, 30 et 7 jours, réglables par établissement, envoyées une fois chacune à qui voit les contrats.

## Droits

- `employment_contract.view/create/sign/terminate/view_salary`. Le responsable RH a les cinq ; le Directeur voit les contrats et les
  salaires ; un chef de service n'a rien. `TEMPLATE_VERSION` 63.

## À trancher

- Faire vérifier les règles de la RDC et la convention collective par un conseil juridique local, puis les valider dans l'écran.
- Écrire les modèles de contrat, d'avenant et d'attestation avec ce conseil.

## Limites

- La Comptabilité n'est pas prévenue d'une mise à disposition entre sociétés.
- Le compteur de jours d'un journalier vient avec le planning (HR-L3) ; les périodes closes avec HR-L7.
- Le salarié ne lit pas encore son contrat : « Mon espace » vient au lot HR-L3.
- La durée de conservation des contrats et des pièces reste à fixer (décision 0095).
