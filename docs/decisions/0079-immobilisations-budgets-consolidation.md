# 0079 — Immobilisations, budgets, prévision et consolidation (lot C-L10)

Spécifications Comptabilité, sections 9.4, 11.5, 12.1, 13.4, 15.5 et 16 ; suite des décisions 0070 à 0078.

## Immobilisations (`/immobilisations`)

- Une **famille** propose les comptes et la durée des prochaines fiches. Nodinno ne propose aucune durée : l'entreprise la choisit.
- Une **fiche** réunit des coûts (achat, frais), chacun lié au besoin à une ligne d'écriture validée, et des composants dont la
  somme fait le coût d'entrée. « Dépenses à enregistrer » montre ce que les comptes portent sans fiche.
- **Seul l'amortissement linéaire est calculé**, au mois : le mois de mise en service compte en entier, celui de la sortie seulement
  s'il est terminé. Le cumul se recalcule depuis le départ et s'arrondit une fois : la dernière dotation solde exactement.
- La dotation du mois est une écriture en brouillard, une ligne par compte, établissement et service. Relancer n'ajoute que ce qui
  manque, mois oubliés compris (RG-IMM-01). Elle se défait à rebours ; corriger son écriture la retire du plan.
- Changer la durée ou la valeur résiduelle vaut pour les mois sans dotation, avec un motif (RG-IMM-02).
- Un bien repris donne son cumul déjà amorti ; il continue sur les mois restants. Reprise par CSV, simulée puis écrite en entier.
- Sortie : dotation complémentaire, valeur nette en charge, prix hors taxe en produit. Comptes proposés, à confirmer. Droit à part
  (`fixed_asset.dispose`), double authentification. **La taxe sur la vente n'est pas calculée.**
- **Contrôle** (RG-IMM-03) : fiches et comptes 20 à 24 et 28, compte par compte. Un écart ou une dotation absente bloque la clôture
  annuelle. Une société qui saisissait ses dotations à la main doit donc d'abord reprendre ses fiches.
- **Inventaire physique** : l'étiquette porte un code QR qui ouvre le site sur le bien ; l'appareil photo du téléphone suffit. Un
  bien non vu ne sort jamais tout seul.

## Budgets (`/budgets`)

- Par établissement et exercice, un montant par mois, service et compte ou groupe de comptes. Deux groupes d'un même service ne se
  recouvrent pas. Les comptes sous le résultat brut d'exploitation se suivent sans service.
- Départ : grille vide, réalisé de l'année passée avec un pourcentage, ou version approuvée. Tableur : même CSV à l'aller et au retour.
- Une personne qui n'y a pas touché approuve. Approuvée, une version ne change plus (déclencheur) ; une révision la remplace.
- Suivi par mois entiers : réalisé, budget, année passée. Ce qui n'était pas prévu reste visible, « hors budget ».
- Chaque nuit, un dépassement au-delà de `accounting.budget_alert` (10 %) prévient une fois par ligne. Sur une facture de frais, le
  reste du budget s'affiche ; rien n'est bloqué (RG-ANA-05).

## Prévision de trésorerie (`/prevision-tresorerie`)

- Par société, semaine et devise, sans conversion. Soldes des comptes de trésorerie, sommes en chemin, factures ouvertes, commandes en
  cours et échéances répétées saisies. Les règlements déjà ordonnés ne comptent qu'une fois.
- Les clients sont décalés de leur retard moyen constaté ; leurs factures en retard et les réservations se montrent à part, non
  comptées. Rien n'est écrit en comptabilité.

## Consolidation de gestion (`/consolidation`)

- **Vue de gestion, pas des comptes consolidés légaux.** Lire ou tenir demande le droit dans tous les établissements de toutes les
  sociétés réunies. Elle utilise la table de correspondance de la société qui consolide.
- Bilan au taux de clôture, résultat au **taux moyen pondéré par jour** des taux du Socle ; l'écart de conversion se montre à part.
  Les capitaux propres ne sont pas repris au taux historique.
- Les tiers du groupe se désignent dans chaque société. Les opérations réciproques sont proposées, puis confirmées une à une : le plus
  petit montant s'élimine, un écart s'explique. Si les livres changent, l'élimination est signalée à reconfirmer.
- Les titres de participation et les intérêts minoritaires ne sont pas traités.

## Reporté ou à trancher avec le comptable

- Amortissement au mois plutôt qu'au jour ; mois de sortie ; comptes 81 et 82, ou 654 et 754 pour une cession courante ; taxe sur les
  ventes de biens ; pondération du taux moyen ; comptes 25, 26 et 27 hors du contrôle.
- Modes dégressif et par unités d'œuvre ; amortissement fiscal distinct ; lien avec la maintenance ; passage d'un bien d'un
  établissement à l'autre ; reste du budget affiché sur une commande d'achat.
