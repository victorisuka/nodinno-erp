# 0071 — Écritures, tiers et états comptables (lot C-L2)

Spécifications Comptabilité, sections 6, 8.1, 11.1, 13.1 et 13.5 ; suite de la décision 0070.

## Saisir (`/ecritures`, `journal_entry.create`)

- Le serveur n'enregistre qu'une écriture **équilibrée et complète**, même en brouillard. Une saisie incomplète reste sur
  le poste (stockage du navigateur, par personne et par établissement) et revient à la prochaine ouverture.
- Équilibre au total **et par établissement** (RG-ECR-05). Le module refuse et demande les lignes de liaison (comptes 18) :
  il n'en ajoute pas seul tant que le compte de liaison n'est pas choisi par le comptable (C-L3).
- Un compte collectif exige un tiers de ce compte ; une charge ou un produit exige un **service**. Les services habituels
  d'un hôtel naissent avec le dossier ; un bouton les ajoute aux dossiers déjà ouverts.
- Pièce en devise : montant d'origine, taux et date. Le taux du Socle est proposé, modifiable ; la contre-valeur doit
  correspondre au centime.
- Un compte « réservé aux automatismes » est fermé à la saisie, sauf pour qui détient `ledger.manage`. Aucun compte n'est
  réservé d'office avant les écritures automatiques.
- Le droit s'exerce **dans chaque établissement des lignes** ; une écriture ne se voit que si toutes ses lignes sont lisibles.

## Valider

- La validation donne le numéro, continu par journal et par exercice, sous le verrou du dossier (RG-ECR-04).
- **Second regard** : l'auteur, ou la dernière personne qui a modifié, ne valide pas au-dessus de
  `accounting.self_validation_limit`. Défaut : 0, donc toujours une autre personne. S'il n'y a personne d'autre, la
  demande est refusée et le message le dit.
- **Justificatif** exigé au-dessus de `accounting.attachment_threshold` (0 : toujours). Une écriture exacte profite de
  celui de l'originale ; une extourne n'en demande pas.
- `journal_entry.validate` accepte un plafond par rôle, en monnaie légale.
- Double authentification obligatoire pour valider, corriger, ouvrir, fermer ou rouvrir un mois (`MFA_REQUISE`). Elle
  sera redemandée au moment d'une clôture ou d'un règlement avec ces lots.
- Validation groupée : une sélection ou des dates, 200 à la fois ; un refus n'empêche pas les autres.

## Corriger et extourner

- Correction : l'originale en montants négatifs, validée aussitôt, puis l'exacte, qui suit la validation normale. Une seule
  fois par écriture ; l'erreur suivante se corrige sur l'exacte. « Annuler seulement » omet l'exacte.
- Extourne : débit et crédit échangés, en brouillard au premier jour du mois suivant, dès son ouverture. Corriger une
  écriture retire son extourne en attente ; une extourne validée se corrige d'abord.

## Garanties de la base

- Une écriture validée, ses lignes et ses justificatifs sont immuables même en SQL ; seul le passage à « corrigée » est
  permis. Équilibre vérifié à la fin de chaque transaction. Rien n'entre dans une période non ouverte.
- Chaque écriture validée porte l'empreinte SHA-256 de son contenu, de ses justificatifs et de la précédente, par journal et
  par exercice. Contrôle chaque nuit, à la demande (`/balance`) et avant de fermer un mois. L'empreinte rend une altération
  détectable ; elle ne remplace pas l'agrément éventuel du logiciel, à vérifier (0070).
- Un mois ne se ferme pas avec un brouillard ni une chaîne rompue.

## États et exports (`/balance`, `/grand-livre/:id`)

- Balance générale et par tiers, grand livre d'un compte. Les soldes ne lisent que les écritures validées ; le brouillard
  figure dans des colonnes à part, avec la mention « provisoire ».
- Un état porte sur un seul exercice. Charges et produits repartent de zéro ; le résultat antérieur non reporté s'affiche
  en note jusqu'aux à-nouveaux (C-L6).
- Calcul direct depuis les lignes : la table de cumuls attend un besoin mesuré.
- Exports CSV du livre-journal, du grand livre et des balances, inscrits à l'audit avec leur empreinte. Un texte qui
  ressemble à une formule est neutralisé.

## Reporté

- Modèles et abonnements d'écritures : « Dupliquer » en attendant. Import CSV d'écritures : C-L4, avec la reprise des soldes.
- Axes événement et immobilisation, code de taxe des lignes : avec les modules et lots qui les portent (C-L7 pour la taxe).
- Tiers repris du Socle et des Achats : C-L3 à C-L5. Lettrage : C-L4.
- Comparaison d'un export avec le précédent : C-L8.
