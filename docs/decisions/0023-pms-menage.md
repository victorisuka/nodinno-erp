# 0023 — PMS, lot P-L7 : ménage (housekeeping) et signalements

## Choix

- **Propreté tracée** (10.1, RG-HSK-03) : un seul service, `rooms.set_cleanliness`, change
  l'état d'une chambre, garde une trace (`pms_cleanlinessevent` : avant, après, motif,
  auteur, heure) et publie `room.cleanliness_changed`. Départ, changement de chambre et
  remise en service passent tous par lui (RG-HSK-01).
- **Contrôle par la gouvernante** : paramètre `pms.inspection_required` (activé par
  défaut). Un ménage terminé met la chambre à « propre » ; la gouvernante la passe à
  « inspectée », ou la refuse avec motif : elle redevient sale et la tâche repasse à faire.
  Sans contrôle, « propre » suffit et une arrivée n'appelle pas de tâche.
- **Liste du jour** (10.2) : produite à la demande (relancée sans doublon : une tâche par
  chambre et par jour), dans l'ordre départ suivi d'une arrivée, départs, recouches,
  arrivées attendues (heure prévue), chambres libres et sales. Une chambre hors service
  n'y figure pas ; une tâche commencée ne bouge plus.
- **Répartition équilibrée** : des blocs d'étages consécutifs, de tailles égales, entre les
  personnes choisies parmi celles qui détiennent `housekeeping.execute` ; la gouvernante
  peut ensuite réattribuer une tâche.
- **Exécution** (E79, mobile) : « commencé », « terminé », « signaler un problème » ; une
  personne ne fait que ses tâches (sauf la gouvernante). Une chambre occupée en « ne pas
  déranger » ne se commence pas ; le souhait (`pms_stay.service_request`) se change depuis
  la tâche.
- **Signalement** (10.3, RG-HSK-05) : reste dans le PMS (`pms_roomissue`) et publie
  `room.issue_reported` pour le futur module Maintenance (décision B8), sans en dépendre.
  Bloquant, il met la chambre hors service (permission `room.block`, mêmes contrôles des
  réservations à réaffecter) ; réglé, la mise hors service est levée et la chambre repasse
  par le ménage.
- **Ce que voit le ménage** (RG-HSK-04) : chambre, type, motif, consignes du client, souhait
  de service ; ni nom, ni folio, ni identité. Testé avec le rôle Femme de chambre.
- Permissions `housekeeping.manage`, `housekeeping.execute`, `room_issue.report`,
  `room_issue.resolve`. Rôles modèles version 14 : nouveaux **Gouvernante** et **Femme de
  chambre** ; Directeur (tout), Réception (signaler), Technicien (régler).
- **Rôles modèles ajoutés** : `mettre_a_jour_roles_modeles` crée désormais dans les
  organisations existantes un rôle modèle nouveau du catalogue (sans toucher un rôle du
  client qui porterait le même code).

## Correctif au passage

- `pms_roomblock` n'avait pas la contrainte unique `(organisation, id)` exigée pour toute
  table cliente (lot P-L1) : ajoutée, elle permet la clé composée du signalement.

## Limites connues

| Sujet | Lot |
|---|---|
| Liste produite chaque matin par une tâche planifiée | P-L8 (clôture) |
| Photo jointe au signalement | à planifier |
| Demande créée dans le module Maintenance | module Maintenance |
| Minibar posté par chambre après contrôle du ménage | avec le POS |
