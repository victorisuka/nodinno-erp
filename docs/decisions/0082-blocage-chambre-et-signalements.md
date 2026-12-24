# 0082 — Maintenance : blocage des chambres et signalements de l'hébergement (lot MT-L3)

Spécifications Maintenance, Blanchisserie et Événements, sections 4.1, 4.6, 11.2, 14 et 17.1. Choix N5 et N6.

## Une chambre, plusieurs raisons de la fermer

- **Seul l'hébergement retire une chambre de la vente.** La maintenance demande ; elle n'écrit jamais dans ses tables.
- **Une chambre a une mise hors service, et une liste de retenues** (`pms_roomhold`) : saisie à la main, panne signalée, ordre de
  travail. Chacune a son motif et sa période. La mise hors service les couvre toutes ; la chambre revient à la vente, « sale », avec
  la dernière. Elle n'est donc levée qu'une fois, quel que soit l'ordre des gestes.
- Chaque retenue porte une clé unique : la même demande envoyée deux fois ne ferme la chambre qu'une fois.
- La réception ne remet pas en vente une chambre retenue par un ordre ; l'ordre s'en charge. Si le module Maintenance est arrêté,
  l'hébergement reprend la main. Une saisie à la main se prolonge ou se raccourcit maintenant sans la lever.
- Les mises hors service posées avant ce lot se comportent comme avant : leur retenue s'écrit au premier geste qui les touche.

## Demander le blocage (fiche de l'ordre)

- Permission sensible `work_order.block_room`, donnée au Directeur et au Responsable technique. Rôles modèles en version 51.
- Trois réponses : **acceptée** ; **réservations en conflit** (la réception reçoit leurs numéros et leurs dates) ; **chambre occupée**
  (la réception et ceux qui peuvent bloquer une chambre décident d'un changement).
- Sans accord, la demande reste ouverte et **repart d'elle-même toutes les cinq minutes** ; responsable et technicien sont prévenus de
  l'accord. Le même message n'est pas renvoyé tant que la réponse ne change pas.
- Les dates suivent la **journée de l'hébergement**, qui n'avance qu'à sa clôture : c'est elle qui dit quelles nuits se vendent.
- Changer la date de fin repasse par le contrôle des réservations. Refusé, l'ancien blocage reste en place.
- Fin prévue atteinte alors que l'ordre est ouvert : la chambre revient à la vente et les responsables sont prévenus. Nodinno ne
  prolonge pas à leur place.
- Le blocage tient jusqu'à la clôture ou l'annulation, travail terminé compris.
- L'écran n'écrit « hors service » que si l'hébergement l'a accepté (RG-ODT-02).

## Pannes signalées par le ménage

- Une panne de `/signalements` devient une demande d'intervention, de type « Autre », au nom de la personne qui l'a signalée. Celles
  signalées avant l'activation du module sont reprises.
- Ordre clôturé : la panne est réglée et sa retenue levée. Tant que la maintenance la suit, elle ne se règle plus depuis le ménage.
- Demande refusée : la panne revient au ménage, qui la règle lui-même.

## Vie privée (RG-ODT-08)

- Le technicien voit « occupée », « ne pas déranger », « hors service » et la date de retour. Ni nom, ni séjour, ni numéro de
  réservation : le détail d'un conflit n'est montré qu'à ceux qui planifient.

## Limites de ce lot

- Une demande rouverte dans les 48 heures ne rouvre pas la panne dans l'hébergement et ne ferme pas la chambre : le nouvel ordre
  redemande le blocage.
- « Occupée » date de la dernière lecture : sans réseau, le téléphone montre l'état de sa copie.
- Les nuits perdues se compteront avec les indicateurs (MT-L5).
