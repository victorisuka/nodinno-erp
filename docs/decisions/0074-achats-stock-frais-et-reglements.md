# 0074 — Schémas des achats et du stock, frais et règlements (lot C-L5)

Spécifications Comptabilité, sections 7.4, 8.3, 8.4, 14.3 et 18 ; suite des décisions 0070 à 0073.

## Des événements qui se suffisent

- La comptabilité ne relit aucune table des achats ni du stock. Les événements passent en **version 2** et portent chaque montant,
  à la précision de sa devise : `purchasing/services/booked.py`, `inventory/services/published.py`.
- La facture reprend exactement ce que chaque réception avait compté. Le reste est un écart de prix, un litige qui attend un avoir,
  ou un arrondi. Avec des livraisons partielles, chaque part est la différence de deux cumuls : aucun centime ne reste en 408.
- Un événement de l'ancienne version devient une anomalie `CONTENU_INCOMPLET`. Il se saisit à la main, puis s'écarte.
- Mouvement de caisse : son **origine** voyage avec lui. L'achat au marché payé en caisse solde le fournisseur au lieu de compter
  la charge deux fois.

## Schémas

| Fait | Écriture |
|---|---|
| Réception validée | Achats (hors taxe, frais et taxe perdue compris) et 4455 / 408 |
| Entrée en stock | Classe 3 / variation de stock |
| Facture bonne à payer | 408, 4452 et écart / 4455 et 401 |
| Retour, réception annulée | L'écriture de réception, en négatif |
| Avoir contrôlé | 401 / 408 pour un retour ou un litige ; sinon remise |
| Sortie, perte, manquant, excédent | Variation de stock / classe 3, une règle par cause |

- **Nature des familles d'articles** : marchandises, matières ou fournitures. Elle choisit les comptes. Une famille sans nature met
  ses pièces en anomalie : rien n'est deviné. Une prestation est « non stockée » et s'arrête à la charge.
- Ces cas passent par les règles d'imputation, comme les autres : proposées, testées, publiées par une autre personne.
- Les sorties des ventes se regroupent par journée et par établissement ; les gestes du magasinier restent un par un.
- Devises : 408 et 4455 se soldent au taux de la réception. La différence avec la facture est un écart de change.
- 408 suit la commande, 401 suit la facture : le lettrage automatique les solde.

## Questions laissées ouvertes

- **Écart de prix d'achat** (charge ou ajustement du stock, et quel compte) : la règle est proposée **sans compte**, donc non publiable.
  Une facture avec un écart attend en anomalie. Si le comptable choisit l'ajustement du stock, cette part du calcul est à refaire.
- **Remise d'un fournisseur** hors facture : même traitement.
- **Repas entre deux sociétés du groupe** : rien n'est compté. Le PMS et le point de vente les refusent déjà.

## Factures de frais (`/factures-frais`)

- Eau, loyer, honoraires : sans commande. Document obligatoire, total du document égal aux lignes, classe 6 ou 2.
- La facture se compte **à sa soumission**, car la dette existe. Au-dessus de `accounting.expense_approval_threshold` (0 par défaut : toujours),
  une autre personne donne son accord. Refusée, son écriture est annulée par son négatif.
- Un numéro ne sert qu'une fois par fournisseur, dans les Achats comme en comptabilité.
- La taxe se saisit telle qu'elle figure sur le document. Récupérable ou non : c'est la personne qui le dit.

## Règlements (`/reglements`)

- Préparer, approuver, exécuter, confirmer. L'écriture naît **à la confirmation**, avec la date et la référence de la banque.
- L'approbation passe par les circuits du CORE (type `payment_order`). Ni la personne qui a préparé, ni celle qui a créé la fiche du
  fournisseur n'approuve. Exécuter, télécharger et confirmer demandent la double authentification.
- Une facture n'est que dans **un seul ordre en cours** (contrainte d'unicité). Il faut que sa pièce soit comptabilisée.
- Paiement partiel, avance versée puis déduite, avoir déduit, retenue à la source due à l'État (compte 447 proposé).
- Virement : coordonnées validées par une autre personne. Un changement de moins de 30 jours est signalé à qui approuve.
- Le fichier de virements ne se télécharge qu'une fois ; son empreinte reste sur l'ordre.
- Une ligne refusée par la banque libère sa facture. Un paiement revenu annule tout l'ordre.
- Une facture suivie par la comptabilité ne se note plus payée à la main dans les Achats.

## Clôture

Avertissement `ECART_STOCK`, non bloquant et à justifier : valeur du stock contre classe 3. Il admet une petite unité par mouvement.

## Limites

- Le fichier de virements est un CSV général : le format de chaque banque reste à fournir.
- Un règlement en espèces sort du journal de caisse de la comptabilité, pas d'une session de caisse.
- Un virement demande une fiche fournisseur des Achats, seule à porter des coordonnées validées.
- L'écart de stock ne se contrôle que si l'établissement et les livres ont la même monnaie.
- Le stock tenu avant ce lot n'est pas en classe 3 : il vient de la reprise des soldes.
- Reporté : rapprochement bancaire (C-L7), immobilisations créées depuis une facture (C-L10).
