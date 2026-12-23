# 0068 — Factures fournisseurs (lot A-L7)

Spécifications Achats, section 8 ; suite des décisions 0059, 0062, 0064 et 0066.

## Saisir (`/factures-fournisseurs`, `supplier_invoice.create`)

- On recopie la facture telle qu'elle est écrite, avec son document en PDF ou en photo. L'écran propose ce qui est reçu et
  pas encore facturé ; plusieurs réceptions et plusieurs commandes tiennent sur une facture, dans une seule devise.
- Le numéro du fournisseur ne sert qu'une fois, majuscules et espaces mis à part. Une facture rejetée le libère.
- L'échéance suit les conditions de la commande, sinon celles du fournisseur : les jours, puis la fin du mois. Elle se
  corrige.
- Le total des lignes, taxes et frais doit être celui du document, à l'arrondi près : une demi-unité de compte de la
  devise par ligne (un demi-centime en USD), et une unité au moins.
- Une saisie jamais rapprochée se supprime ; ensuite, elle se rejette avec un motif.

## Rapprocher

- La comparaison se fait par **ligne de commande**, toutes livraisons confondues, et non par ligne de réception : une
  livraison tardive comble d'elle-même un écart de quantité. Les livraisons servent dans l'ordre d'arrivée, chacune au
  prix de la version reçue. C'est pourquoi il n'y a pas de table de rapprochement : le résultat est sur la ligne facturée.
- Écarts : quantité, prix, taxe, frais, ligne sans commande. Chaque ligne est jugée seule : deux erreurs ne se compensent
  pas. Un prix plus bas ne demande aucun accord.
- Une quantité reçue se facture une fois. Entre deux factures ouvertes, la première saisie passe d'abord. Les commandes
  sont verrouillées pendant le calcul.
- Une réception, une contrepassation ou un rejet recalcule les factures ouvertes de la commande ; la personne qui a saisi
  est prévenue quand l'écart disparaît.
- Une réception couverte par une facture bonne à payer ne se contrepasse plus : ce sera un retour (A-L8).

## Tolérance

Un écart passe s'il respecte le pourcentage (`purchasing.invoice_tolerance_percent`, 2) **et** si la somme des écarts de la
facture reste sous le montant (`purchasing.invoice_tolerance_amount`, 0). Le montant est à fixer par le porteur du projet :
à zéro, tout écart demande un accord.

## Décider

- « Bonne à payer » est un geste du Comptable. `purchasing.invoice_auto_approve` (non au départ) le rend automatique pour
  une facture conforme.
- Un écart hors tolérance se règle par un avoir attendu, ou par l'accord d'une autre personne
  (`supplier_invoice.accept_variance`). Aucune personne ayant saisi ou modifié la facture ne peut l'accepter.
- Ce droit a un plafond, dans la devise de l'établissement. Le rôle modèle Directeur l'a **à zéro** : un montant est à
  fixer dans le rôle avant de pouvoir accepter. La demande d'accord ne part qu'aux personnes dont le plafond suffit.
- Ce qui n'est pas reçu ou pas commandé ne s'accepte jamais : avoir, ou attente de la livraison.
- Avec un avoir attendu, la facture se paie pour sa part justifiée ; le reste est en litige.
- Bonne à payer, elle est figée, en base aussi. Les factures d'un fournisseur bloqué pour factures attendent.

## Règlement

Aucun paiement dans les Achats. Date, moyen et référence se notent pour information, et s'annulent avec un motif.

## Vers la comptabilité

`purchasing.supplier_invoice_approved` porte le total, l'avoir attendu, les écarts acceptés, le taux de la date de facture
et l'écart de change depuis la réception. Le stock n'est jamais revalorisé. Le compte de charge d'un écart de prix reste à
confirmer par le comptable.

## Suivre

La commande montre ses factures et leur avancement, à part de celui des livraisons. Suivi des achats : factures en écart.
Rapports : reçu non facturé à une date, écarts de facture et qui les a acceptés, échéancier par devise ; tous dans
l'export.

## Choix

- Un **achat direct** est déjà payé, reçu à l'appui : il ne se facture pas et n'apparaît pas dans « Reçu non facturé ».
- Paire à risque signalée : recevoir (`goods_receipt.create`) et valider les factures (`supplier_invoice.approve`).
- Un module avec une facture saisie ou en écart ne se désactive pas.

## Reporté

Avoirs, retours et suivi des avoirs attendus : lot A-L8. Régulariser une ligne sans commande par une commande faite après
coup : non prévu, l'avoir est la seule réponse.
