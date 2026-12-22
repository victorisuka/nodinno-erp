# 0020 — PMS, lot P-L4 : planning graphique

## Choix

- **Écran E67 `/planning`** (5.3) : chambres en lignes, groupées par type (ordre d'affichage
  du type, puis numéro), nuits en colonnes, sur 1, 2 ou 4 semaines (62 nuits au plus côté
  serveur). Une ligne d'en-tête par type donne les chambres libres de chaque nuit (rouge si
  négatif, en sur-réservation ; orange à zéro). Une arrivée commence à la mi-journée et un
  départ finit à la mi-journée, comme sur un planning hôtelier.
- **Couleur par état** : option, confirmée, arrivée, partie ; une sur-réservation est
  cerclée de rouge. Mises hors service hachurées, avec leur motif. Les réservations sans
  chambre s'affichent sous leur type, en ligne « À placer », rangées sans chevauchement.
- **Un seul service** (`planning.board`) charge chambres, historiques de type, mises hors
  service et réservations en quelques requêtes, puis assemble en mémoire : 100 chambres sur
  4 semaines en 10 requêtes au plus (testé). Les options échues et les réservations annulées
  n'apparaissent pas.
- **Glisser-déposer** (`reservations.move`, `POST /reservations/{id}/move`) : autre
  chambre ou autres dates, même durée. C'est une modification : mêmes contrôles (chambre
  libre, type, restrictions, disponibilité du type, version) et prix recalculé. Vers une
  chambre d'un autre type, la réservation **change de type** et son prix est recalculé.
  Rien n'est déplacé à l'écran avant la réponse : un refus laisse la barre en place et
  affiche le motif ; un conflit de version (409) aussi, et le planning se recharge.
- **Clavier** : chaque réservation est un bouton (Entrée ouvre la fiche) ;
  Alt + flèches gauche/droite décale d'une nuit, Alt + haut/bas change de chambre.
- **Temps réel** : l'événement `reservation.changed`, déjà émis, recharge le planning des
  autres postes.
- Seules les options et réservations confirmées se déplacent ; un client arrivé changera de
  chambre au lot P-L5.

## Reste à faire

| Sujet | Lot |
|---|---|
| Changement de chambre d'un client présent | P-L5 |
| Consultation hors ligne de la dernière copie (section 15) | à décider |
| Propreté et statut housekeeping en direct sur le planning | P-L7 |
