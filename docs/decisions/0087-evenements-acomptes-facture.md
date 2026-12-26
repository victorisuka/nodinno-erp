# 0087 — Événements : acomptes, confirmation, annulation et facture (lot EV-L3)

Spécifications Maintenance, Blanchisserie et Événements, sections 9.3 à 9.6, 10.2, 10.5, 10.6, 11 et 16.

## Acomptes

- Un acompte est un **encaissement du Socle** dont l'origine est le dossier (`event_booking`). Il va en avance reçue (4191), jamais en
  produit (RG-DVS-05). Le module ne tient aucune copie de l'argent.
- L'échéancier (`events_instalment`) est créé à l'accord du client, depuis le contrat signé, et refait par chaque avenant accepté.
  Une date déjà passée le jour de la signature devient ce jour-là.
- Ce qui est reçu couvre les échéances **dans l'ordre**. L'état d'une échéance se calcule donc à la lecture : un chèque impayé ou un
  remboursement la rouvre sans autre écriture. Un chèque ne compte qu'une fois vérifié.
- Un acompte dans une autre devise compte au taux du jour de son encaissement, comme le fera son affectation.
- Le commercial est prévenu d'un encaissement, d'un impayé, et une fois par échéance en retard. La relance du client est un e-mail bilingue
  préparé, avec un mot facultatif.

## Confirmation

- Il faut un devis accepté **et** tout ce que l'échéancier demande à ce jour. Sans l'argent, il faut `event.override` et un motif, tracé.
- L'espace est contrôlé à nouveau et retenu dans la même transaction : l'argent arrivé après la fin de l'option est gardé, mais la salle
  doit être libre. Un créneau changé depuis l'accord impose une nouvelle version.
- Un événement confirmé change encore de salle ou d'heure, jamais au second rang ; son client ne change plus.
- Toute version qui le baisse au-delà de `events.decrease_percent` (0 : toute baisse) passe par le circuit `event_discount` (RG-DVS-07).
- Le nombre garanti part du devis. Il baisse jusqu'à `events.guaranteed_days` jours avant (7), puis il ne peut qu'augmenter dans la capacité.

## Annulation

- Le barème et la date de l'événement sont ceux du **contrat signé** (RG-DVS-06). Un contrat signé s'annule même avant la confirmation.
- La pénalité est un montant **taxes comprises**, comme le client l'a lu. Elle reprend au prorata les familles et les taxes du devis ;
  les centimes d'arrondi vont au hors taxe, pour que la facture dise exactement le montant signé.
- Les acomptes s'y imputent ; le surplus reste un crédit du client, à rembourser depuis l'encaissement (règles du Socle).
- Lever la pénalité demande `event.override` et laisse une trace.
- Un dossier avec contrat signé et argent reçu ne se marque plus « perdu » : il s'annule (`CONTRAT_SIGNE`).

## Compte et facture finale

- Prix et remises sont ceux du devis signé ; la taxe est celle du Socle à la date de la facture. Une ligne par personne suit
  le plus grand du nombre garanti et des personnes venues (RG-EXE-01). Les autres lignes restent celles du contrat ; le reste s'ajoute en
  suppléments (`events_supplement`).
- L'hébergement est cité sur la facture, sans montant (RG-EXE-03).
- La facture reprend des lignes déjà calculées (décision B4) : une remise accordée dans le module ne demande pas un second accord. La
  personne envoie le total qu'elle a relu ; s'il a changé, la facture est refusée (`TOTAL_CHANGE`).
- Émettre la facture affecte les acomptes et clôt le dossier. Une correction passe par un avoir du Socle ; un avoir total permet de rouvrir
  le compte (RG-EXE-06).

## Droits

- `event.confirm`, `event.cancel` : Commercial, Directeur. `event.bill` : Commercial, Comptable, Directeur. `event.override` : Directeur.
- Le commercial reçoit `payment.create` et `invoice.view`, pour remettre au client la facture qu'il émet. Les espèces demandent en plus une caisse ouverte, qu'il n'a pas. Rôles modèles en version 56.

## À valider avec le comptable avant la mise en service

- Taxe sur les acomptes et exigibilité ; taxe d'une pénalité d'annulation et son compte de produit : comme pour l'hôtel, la règle
  proposée ne fixe pas de compte, la pièce attend en anomalie jusqu'à ce qu'il soit choisi.
- La règle « pénalité » de la comptabilité porte un seul département, l'hébergement, y compris pour un événement.

## Limites de ce lot

- Pas de commission d'apporteur d'affaires : le besoin reste à confirmer avec le client pilote.
- Pas de passage « en cours » ni de fiche d'exécution (EV-L4), de bloc de chambres (EV-L5), d'addition du point de vente rattachée ni de
  bilan (EV-L6).
