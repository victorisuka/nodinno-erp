# 0065 — Achat direct (lot A-L9)

Spécifications Achats, 5.6 ; adaptation D9 de la décision 0059 ; suite des décisions 0062 et 0064.

## Déroulement

- Un seul envoi crée la commande, la réception validée et, si on le demande, la sortie de caisse. Tout s'écrit, ou
  rien. Le même envoi répété ne compte qu'une fois.
- La photo ou le PDF du reçu est obligatoire. Le prix payé se saisit : aucun prix n'est proposé à sa place.
- Le fournisseur reste obligatoire (RG-BCO-01) ; une fiche « Marché » suffit pour les vendeurs sans facture.
- L'approbation suit, avec le même circuit que les commandes. Accordé, l'achat est soldé. Il n'a ni bon de commande,
  ni envoi au fournisseur.

## Plafond

- `purchasing.direct_purchase_limit`, par établissement, dans sa devise. **Zéro au départ : l'achat direct est fermé**
  tant que l'établissement n'a pas choisi son montant.
- Il se compare au total converti, taxes et frais compris. Plusieurs achats rapprochés chez le même fournisseur
  restent signalés à l'approbateur (RG-APP-05), sans blocage.

## Refus et annulation

- La marchandise est là et l'argent est sorti : un refus n'annule rien de lui-même. L'achat apparaît « Refusé » ;
  il se soumet de nouveau, ou s'annule. Son contenu ne se modifie jamais.
- L'annulation (`goods_receipt.reverse`) sort le stock au même coût et ferme la demande d'accord. La réception d'un
  achat direct ne se contrepasse pas seule.

## Caisse

- L'argent sort de la session ouverte par la personne elle-même, comme dépense justifiée par le numéro de l'achat.
  Sans caisse ouverte, ou dans une devise qu'elle n'accepte pas, l'achat est noté « réglé hors caisse ».
- À l'annulation, l'argent revient dans cette session si elle est encore ouverte. Une caisse en clôture ou fermée ne
  bouge plus : la fiche le dit, et l'argent rendu se note à la main.
- Le module n'écrit pas dans la caisse : il passe par `add_movement` et `give_back` du Socle. La clé d'idempotence du
  mouvement relie les deux.

## Droits

`purchase_order.buy_direct`, sensible : Directeur et Acheteur (rôles modèles, version 35). Ce droit couvre la
réception, même si l'établissement interdit à l'acheteur de recevoir ses commandes ; l'acheteur n'approuve jamais son
propre achat. Le reçu porte les prix : il faut le droit de les voir.
