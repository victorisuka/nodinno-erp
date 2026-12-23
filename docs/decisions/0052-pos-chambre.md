# 0052 — Point de vente : chambre du client et repas compris (lot V-L6)

Spécifications du POS, sections 7.1 à 7.5.

## Quel hôtel

- **L'établissement lui-même, sinon celui auquel il est rattaché**, si l'hébergement y est actif et si la
  société est la même. Un hôtel d'une autre société n'est pas proposé : il faudrait une refacturation entre
  sociétés, à valider avec le comptable.
- Le point de vente appelle l'hébergement par un seul service (`pms/services/dining.py`). L'hébergement ne
  connaît pas le point de vente.

## Imputation

- **Une part entière va sur la chambre.** Pour n'en mettre que la moitié, on partage d'abord l'addition.
- **Ni facture ni encaissement au restaurant** : une charge par ligne va sur le folio, avec ses taxes déjà
  calculées, et la facture sort au départ. Le client signe un bon qui « ne vaut pas facture ».
- **Le serveur voit la chambre, les noms et les dates**, jamais le solde ni le plafond. Un refus dit seulement
  que ce n'est pas possible.
- **Séjour en cours et plafond sont vérifiés au moment d'imputer**, sous verrou : un départ enregistré au même
  instant l'emporte ou attend.
- **La réception règle chaque séjour** : permise, bloquée, ou permise au-delà du plafond (droit
  `credit.override` et motif, tracés).
- Un folio dans une autre devise reçoit la charge convertie au taux du jour.

## Annulation

- **Un responsable (`bill.refund`) annule avec un motif**, tant que le folio n'est pas facturé ; ensuite, c'est
  un avoir à la réception. Des charges opposées suivent la charge là où elle a été transférée.
- **L'addition annulée reste** (`imputation_annulee`) et une copie redevient à payer. Une commande close se
  rouvre dans une caisse ouverte du lieu.
- **La réception ne corrige pas une charge du restaurant** : elle s'annule au point de vente. Un ajustement
  négatif reste possible.
- **La vente reste au jour où elle a eu lieu** ; l'annulation se déduit le jour où elle est faite.

## Repas compris

- **Le plan tarifaire dit quels repas il comprend**, l'article dit quel repas il peut servir. La réservation
  copie les repas à sa confirmation ; une réservation plus ancienne suit le plan actuel.
- **Un article vaut un droit ; un droit par personne, par repas et par jour**, enfants compris. Petit-déjeuner du
  lendemain de l'arrivée au jour du départ ; déjeuner et dîner du jour de l'arrivée à la veille du départ.
- **Le jour est celui du calendrier de l'hôtel**, pas la journée d'exploitation.
- **L'article compris sort de l'addition, options comprises.** Il n'est ni une vente ni un encaissement : le
  rapport le compte à part, au prix de la carte.
- **Retirer l'inclusion ou annuler la commande rend le droit.** Une ligne comprise ne se modifie ni ne
  s'annule avant.
- **Si tout est compris, la commande se termine d'un geste**, sans paiement ni facture.

## Droits

`bill.charge_to_room` : Serveur, Chef de salle, Caissier, Directeur. L'annulation demande `bill.refund`.

## Limites connues

| Sujet | Suite |
|---|---|
| Part de la restauration dans le prix d'une chambre avec repas compris (chiffre d'affaires, taxes) | Comptable |
| Imputation entre deux sociétés | Comptable, puis refacturation |
| Le bon signé reste en papier : pas de signature sur tablette | À décider |
| Régime propre aux enfants (âge, demi-tarif) | À décider |
| Taille du paquet frontend (avertissement de Vite au-delà de 500 kB) | Constaté au build |
| Règlement de factures de plusieurs établissements par un seul encaissement | 0011 |
| Sort du solde des bons cadeaux expirés (produit ou dette) | 0013, comptable |
| Adaptateur réel de facture normalisée en RDC (certification) | 0014, comptable |
