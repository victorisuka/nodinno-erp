# 0009 — Socle partagé, lot L2 : devises, taux de change et taxes

Pays de lancement confirmé : **République démocratique du Congo**.

## Profil pays RDC (décision S9), modifiable à l'écran

- Devises USD et CDF, 2 décimales, arrondi au plus proche.
- Familles de vente : hébergement, restauration, boissons, services, divers.
- TVA 16 % ajoutée au prix, sur toutes les familles.
- **Non préchargés**, à saisir selon la province et à valider avec un comptable : taxe de
  séjour (montant fixe par nuit et par personne), service, taux réduits ou exonérations.
- Le profil se charge depuis l'écran Taxes (« Charger le profil du pays ») ; il ne remplace
  jamais ce qui existe déjà.

## Choix

- **Montants** : `Decimal` partout, jamais de nombre à virgule flottante (S4). Les montants
  calculés sont renvoyés en texte, à la précision de leur devise.
- **Arrondi** : une règle par devise (au plus proche, bancaire, à l'inférieur), appliquée par
  ligne de taxe puis totalisée (RG-TAX-03). Un pas de caisse optionnel (par exemple 50 CDF)
  servira au rendu de monnaie. La règle se fige à la première facture (`locked`, posé en L3).
- **Taux de change** : saisis par l'organisation, datés à la seconde, plusieurs par jour.
  Une conversion prend le dernier taux au plus tard à la date ; si seul USD→CDF existe, le
  sens CDF→USD utilise son inverse. Sans taux : refus `TAUX_CHANGE_ABSENT`, jamais de taux
  inventé (RG-DEV-02).
- **Taxes** : pourcentage ou montant fixe par unité, incluse ou ajoutée, ordre d'application
  et cascade, portée par familles de vente et par établissements. Une taxe incluse : le
  hors-taxe s'obtient en divisant (116 TTC donne 100 HT), et la TVA arrondie complète
  exactement le prix affiché (10,00 TTC donne 8,62 + 1,38).
- **Taux datés** : un nouveau taux clôt le précédent à sa date de début, rien n'est réécrit.
  La base refuse deux périodes qui se chevauchent (contrainte d'exclusion, extension
  `btree_gist`, créée par la migration avec le compte propriétaire). Une taxe se clôture,
  elle ne se supprime pas.
- **Exonérations** par client, pour une taxe ou toutes, avec motif obligatoire et dates.
- **Droits** : `tax.manage` et `currency.manage`, valables seulement sur toute l'organisation ;
  donnés au rôle modèle Comptable (version 3) et, comme toujours, à l'Administrateur.
- **Service de calcul unique** (`apps/socle/services/taxes.calculate`) pour PMS, POS et
  Événements : aucun module ne calcule ses taxes lui-même (risque 16.2).

## Reste à faire

| Sujet | Lot |
|---|---|
| Copie du taux et de la règle d'arrondi sur la facture, gel de la devise | L3 |
| Événement `taux_change.modifie` | L7 |
| Écran des exonérations sur la fiche client (l'API existe) | L3 |
| Mentions légales et numérotation propres au profil RDC (facture normalisée) | L3, avec un comptable |
