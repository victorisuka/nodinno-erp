# 0069 — Retours et avoirs fournisseurs (lot A-L8)

Spécifications Achats, section 9 ; suite des décisions 0064 et 0068.

## Rendre (`/retours-fournisseurs`, `supplier_return.create`)

- Un retour part toujours d'**une réception validée** et de ses lignes stockées. Ce qui est refusé au quai repart avec le
  livreur : ce n'est pas un retour. Un achat direct s'annule depuis sa fiche.
- La quantité se compte dans l'unité de la réception, ou en unité de stock pour un carton entamé. Jamais plus que
  l'accepté moins les retours déjà faits, ni que le stock du dépôt, **même là où le stock peut passer sous zéro**.
- Le motif est demandé à la validation, dans la même liste que les refus. Le dépôt de la réception est proposé ; un autre
  se choisit si la marchandise a été transférée. Le lot est celui de la réception.
- À la validation : numéro (`RF-{ETB}-{YYYY}-{N}`), sortie du stock et bon à faire signer, sans aucun prix.
- Le stock sort **au coût d'entrée**, par une entrée négative et non par une sortie : les entrées nettes du stock restent
  égales aux achats nets des retours. Une contrepassation fait le chemin inverse, au même coût et sur les mêmes lots.
- Une réception dont un retour est validé ne se contrepasse plus.

## Avoir ou remplacement

- **Avoir** : la part pas encore facturée cesse simplement d'être facturable ; les factures ouvertes sont comparées de
  nouveau. Seule la part déjà couverte par une facture contrôlée attend un avoir, au prix payé, taxes comprises, sans
  compter deux fois un écart pour lequel un avoir est déjà dû.
- **Remplacement** : la quantité redevient attendue sur la commande, qui se rouvre si elle était soldée. Le remplacement
  reprend sa part des frais et ne se facture pas une seconde fois. Un surplus rendu n'est pas commandé de nouveau.
- Une commande soldée sans son remplacement transforme la part déjà facturée en avoir attendu.
- Un retour ne se contrepasse plus si un avoir y est rattaché, ou si son remplacement est arrivé.

## Avoirs reçus (`supplier_invoice.create`, puis `supplier_invoice.approve`)

- Un avoir porte sur **une facture contrôlée**, dans sa devise : pour un retour, pour un écart, ou pour une autre raison
  (geste commercial). Son numéro ne sert qu'une fois par fournisseur. Le document est facultatif.
- La somme des avoirs, saisis compris, ne dépasse jamais la facture (RG-RET-03).
- Saisi, il ne compte pas encore. Contrôlé, il est définitif, en base aussi (RG-RET-06). La même personne peut saisir et
  contrôler si elle a les deux droits : les spécifications n'exigent pas deux personnes.
- Chaque attente se suit seule : un geste commercial ne solde pas l'avoir d'un retour. Une unité d'arrondi par ligne n'est
  pas une dette.

## Ce qui reste à payer

Total − avoirs contrôlés − avoirs encore attendus. Une facture entièrement couverte quitte l'échéancier. Le montant réglé
est gardé avec le règlement ; un avoir reçu ensuite devient un crédit chez le fournisseur, affiché sur la facture.

## Suivre

Avoirs attendus, avec leur ancienneté : onglet de l'écran, suivi des achats, rapport et export. Les achats du rapport sont
nets des retours ; « Reçu non facturé » tient compte des retours à la date demandée.

## Vers la comptabilité

`purchasing.goods_returned`, `purchasing.return_reversed` et `purchasing.supplier_credit_note_approved`, ce dernier avec le
taux de la date de l'avoir. Aucune écriture dans ce module.

## Reporté

- Renoncer au reste d'un avoir attendu : rien ne le permet, car ce serait payer un écart sans l'accord de RG-FFO-03.
- Suivre l'utilisation d'un crédit du fournisseur sur une autre facture.
