# 0089 — Événements : contingent de chambres demandé à l'hôtel (lot EV-L5)

Spécifications Maintenance, Blanchisserie et Événements, sections 9.5, 10.1, 10.3, 11 et 12.5 (écran E206).

## Qui tient quoi

- L'hôtel tient les chambres : un contingent est un **groupe ordinaire du PMS**, avec une date de libération (`release_on`) et la clé du
  demandeur (`holder`, par exemple `events:<dossier>`). Une réservation par chambre, donc la disponibilité, le planning, les arrivées
  et les folios n'ont rien de nouveau à apprendre.
- Le dossier ne garde que sa demande et la réponse (`events_lodging`, `events_lodgingline`). Les chambres prises et restantes se
  relisent chez l'hôtel (`allotments.situation`). Il ne lit ni ne modifie jamais une réservation, et ne voit aucun nom d'occupant.
- Le service s'appelle `pms/services/allotments.py` et non « bloc » : un blocage désigne déjà une chambre hors service.

## Demander

- La demande se prépare à tout moment et part **après** la transaction de confirmation, par l'événement
  `events.booking_confirmed`. Un refus de l'hôtel ne défait jamais la confirmation.
- L'hôtel accorde **ce qui est libre**, ligne par ligne, et dit ce qui manque et quelles nuits. Le commercial est prévenu et peut
  redemander le reste, qui rejoint le même groupe. Aucune sur-réservation n'est possible par ce chemin.
- Le plafond de crédit du client se contrôle sur tout le contingent : dépassé, rien n'est accordé.
- Les restrictions de séjour de l'hôtel s'appliquent. Un contingent ne porte pas de dérogation.
- Une ligne accordée ne peut plus qu'augmenter. Baisser, changer de type ou de dates se règle avec la réception, sur le groupe.

## Prix négocié

- Le prix se donne par nuit et par chambre. Il remplace le tarif, le supplément d'adulte et la remise du plan ; enfants et lits d'appoint
  s'y ajoutent au tarif courant. Les taxes suivent le régime des tarifs de chambre.
- Il reste sur la réservation (`agreed_price`) : une prolongation le garde. Changer le type ou le plan l'efface.
- L'écran ne montre pas le tarif habituel et aucun seuil ne limite la négociation : `event.edit` suffit.
- L'hébergement se facture par l'hôtel (RG-EXE-03) : au client de l'événement, à chaque occupant, ou les deux.

## Libérer

- « Sans nom » est une marque explicite (`awaiting_name`), levée quand la réception nomme l'occupant, même s'il s'agit du client
  lui-même, ou quand la chambre quitte le groupe.
- Le jour de libération commence avec la journée d'exploitation de l'horloge, pas avec la clôture de l'hôtel : une clôture oubliée ne
  retient pas les chambres. Une tâche passe chaque minute.
- Une chambre sans nom s'annule **sans pénalité de l'hôtel**, quel que soit son plan. Une fois nommée, elle suit la règle du plan.
- Tant qu'une chambre est sans nom, aucun lien de pré-enregistrement ne part : l'occupant le recevra une fois nommé.
- L'annulation de l'événement rend toutes les chambres non arrivées, nommées ou non, sans pénalité de l'hôtel : la pénalité est celle du
  contrat de l'événement. Un client déjà arrivé reste.
- La fiche de l'hébergement annonce les chambres accordées et non rendues ; une libération la signale comme dépassée.

## Limites de ce lot

- Déplacer l'événement ne déplace pas ses chambres : la réception change les dates du groupe.
- La quantité au devis et le contingent ne sont pas comparés ; l'écran rappelle seulement les lignes d'hébergement du devis.
- Une chambre rendue ne se redemande pas sur la même ligne : la réception l'ajoute au groupe.
- Un groupe compte au plus 100 chambres.
- Pas d'avertissement avant la date de libération.
