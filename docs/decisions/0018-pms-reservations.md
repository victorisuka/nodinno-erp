# 0018 — PMS, lot P-L3 : disponibilité, réservations, protection contre la sur-réservation

## Choix

- **Disponibilité calculée, jamais stockée** (RG-DIS-01) : pour un type et une nuit,
  chambres du type ce jour-là (historique daté), actives, non mises hors service, moins
  les réservations qui occupent (confirmées, arrivées, options non échues). Une option
  échue libère ses nuits **aussitôt**, avant même que la tâche périodique l'annule
  (RG-DIS-05). Un départ le jour J ne bloque pas une arrivée le jour J (`[arrivée, départ)`).
- **Deux protections, indépendantes de l'interface** (5.4) :
  1. au niveau du type, la ligne du type est verrouillée (`select_for_update`) et la
     disponibilité recomptée nuit par nuit dans la même transaction ; testé avec 20
     réservations simultanées de la dernière chambre : une seule réussit ;
  2. au niveau de la chambre, la contrainte d'exclusion `reservation_room_no_overlap`
     refuse deux réservations actives qui se chevauchent sur la même chambre.
- **Sur-réservation contrôlée** (5.5) : paramètre `pms.overbooking_rooms` (0 par défaut,
  donc désactivée), en chambres par type et par nuit, et permission
  `reservation.overbook`. La réservation est marquée « en sur-réservation ».
- **Création** (12.1) : clé d'idempotence obligatoire (en-tête `Idempotency-Key`), même clé
  = même réservation. Source obligatoire ; agence ou société obligatoire pour ces sources,
  référence externe pour une plateforme. Numéro `RES-{ETB}-{YYYY}-{N}`. Prix par nuit
  **copiés** (P6) : un changement de grille ne touche jamais une réservation ; il la liste
  (`RATE_IMPACT`).
- **Restrictions** (RG-TAR-05) : refusées, sauf dérogation avec permission
  `reservation.override` **et** motif, conservé sur la réservation et journalisé.
- **Option** : réservation non confirmée avec échéance ; elle occupe la chambre jusqu'à
  l'échéance. Confirmer une option échue revérifie la disponibilité. Tâche Celery
  `apps.pms.tasks.expire_options` chaque minute. Seule une option jamais confirmée et sans
  acompte se supprime (décision B2).
- **Règles copiées à la confirmation** (RG-RES-05) : délai d'annulation, pénalité,
  acompte (`policy`). L'acompte demandé et son échéance en découlent.
- **Modification** (6.3) : aperçu (ancien total, nouveau total, différence) puis
  application avec numéro de version. Changer seulement les dates garde le prix des nuits
  conservées ; changer de type, de plan ou de personnes recalcule tout. Changer de type
  retire la chambre.
- **Annulation et non-présentation** (6.6, 6.7) : motif obligatoire. Limite sans frais =
  heure d'arrivée usuelle (`pms.check_in_time`, fuseau de l'hôtel) moins le délai du plan.
  Au-delà, pénalité hors taxe (nuits ou pourcentage) **facturée par le Socle** (facture
  d'origine `reservation_penalty`), à laquelle les acomptes sont affectés. Lever la
  pénalité demande `reservation.override` et est journalisé. Non-présentation possible à
  partir du jour d'arrivée.
- **Acomptes** (décision B5) : encaissements du Socle d'origine `reservation`, lus par
  `payments.by_origin` (interface de service, pas de lecture des tables du Socle).
- **Événements** : `reservation.created`, `reservation.modified`, `reservation.cancelled`,
  `reservation.no_show` (producteur `pms`).
- **Branchements** : les réservations bloquent une mise hors service ou un archivage de
  chambre (`BLOCK_CONFLICTS`, `ARCHIVE_BLOCKERS`).
- Rôles modèles version 11 : Directeur `reservation.override`, `reservation.overbook`,
  `reservation.cancel` ; Réception `reservation.cancel`.

## Correctifs au passage

- Socle : une facture émise entre minuit et l'heure de bascule (date d'exploitation = la
  veille) prend le taux de change en vigueur au moment de l'émission.
- Tests : les taux de taxe du jeu d'essai sont en vigueur depuis 2020 (sinon, avant
  6 h, la première nuit n'avait pas de taxe).

## Reste à faire

| Sujet | Lot |
|---|---|
| Confirmation de réservation (PDF, e-mail) | après P-L6 |
| Planning graphique, déplacement à la souris | P-L4 |
| Arrivée, séjour, départ | P-L5 |
| Groupes, allotements, liste d'attente | P-L9 |
| Retrait du module de démonstration (B7) | prochain lot |
