# 0025 — PMS, lot P-L9 : agences, comptes société, groupes et liste d'attente

## Choix

- **Agence** (`pms_agency`, 9.1) : conditions d'un client du Socle de catégorie « agence » ;
  taux général et taux particuliers. Le plus précis l'emporte : plan et type, plan, type,
  puis taux de l'agence (même logique que les tarifs).
- **Commission** (`pms_commission`) : calculée au départ sur le hors taxe **réellement
  facturé**, net des avoirs (RG-AGE-01), lu par `invoices.net_by_family`. Base paramétrable
  (`pms.commission_basis`) : hébergement (défaut) ou tout le séjour, toujours hors taxe. Sur
  une pénalité, seulement si la fiche de l'agence le prévoit (RG-AGE-02). Jamais montrée sur
  la facture du client.
- **Avoir ultérieur** : le PMS lit `credit_note.issued` (premier abonnement d'un module) et
  recalcule ; une livraison répétée est sans effet. Due, la commission change de montant ;
  payée, elle est figée par la base (déclencheur) et un **ajustement** est créé (RG-AGE-03).
  Annulée par une personne, elle ne revient pas.
- **Compte société** (9.2) : une société dont la fiche porte un plafond de crédit. Encours =
  factures dues dans toute l'organisation + folios ouverts à son nom, dans la devise de sa
  fiche (à défaut, celle de l'organisation). Au départ, son folio est facturé et reste dû
  sans dérogation tant que le plafond tient (RG-AGE-04).
- **Dépassement du plafond** (RG-AGE-05, RG-FOL-07) : refus `PLAFOND_DEPASSE` à la
  réservation, à l'arrivée, à la saisie ou au transfert d'une charge, sauf accord explicite
  d'une personne détenant `credit.override`, avec motif journalisé. Les nuitées d'un séjour
  commencé ne sont jamais bloquées ; la clôture avertit. Au départ, il faut encaisser ou
  passer par le départ non soldé autorisé.
- **Groupe** (`pms_reservationgroup`, 6.8) : toutes les chambres sont réservées ou aucune ;
  chaque chambre reste une réservation ordinaire, avec sa pénalité (RG-RES-07). Le
  responsable est sur le groupe ; le client de la réservation devient l'occupant nommé.
  Facturation au responsable, par occupant, ou mixte (nuitées au responsable, le reste à
  l'occupant, par le routage des folios). Le plafond se contrôle sur le total. Arrivée par
  lot : chaque chambre réussit ou échoue seule, avec son motif ; chambre prête proposée.
- **Liste d'attente** (`pms_waitlistentry`, 6.9) : seulement si le type est complet. Toute
  libération (annulation, modification, option échue, départ, remise en service) relance le
  contrôle ; une notification par libération à qui peut réserver. La chambre n'est pas
  retenue : la conversion repasse tous les contrôles.
- **Rapport par source** (9.3) : nuits et chiffre des séjours partis sur la période ;
  annulations et non-présentations parmi les arrivées de la période.
- Permissions `agency.manage` et `credit.override` (sensible). Rôles modèles version 16 :
  Directeur (les deux), Comptable (agences).

## Correctif au passage

- Les acomptes d'une réservation allaient toujours au premier folio, même payé par un autre
  client : le Socle aurait refusé l'affectation et bloqué le départ. Un acompte ne va plus
  qu'à un folio que son payeur peut régler ; sinon il reste un crédit sur son compte.

## Limites et points à confirmer

| Sujet | Suite |
|---|---|
| Relances des factures de société à échéance (9.2) | fait au Socle : décision 0028 |
| Le règlement d'une commission est enregistré, pas payé : le Socle n'a pas de paiement sortant | à décider |
| Commission sur la taxe de séjour (point ouvert 16.8) : exclue, comme toute taxe | à confirmer par le comptable |
| L'encours ne compte pas les réservations futures déjà confirmées | à confirmer |
| Ajouter une chambre à un groupe existant | fait : décision 0032 |
