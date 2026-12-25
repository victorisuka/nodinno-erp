# 0083 — Maintenance : préventif, contrôles obligatoires et contrats (lot MT-L4)

Spécifications Maintenance, Blanchisserie et Événements, sections 3.3, 5.1, 5.2, 12.2, 14 à 17.

## Un passage par équipement

- Un plan suit un équipement, une famille (partout ou dans un lieu) ou un lieu. **Chaque équipement suivi a son propre passage**, son
  compteur et son ordre : l'historique de la fiche et le blocage d'une chambre restent justes.
- La liste se met à jour seule : un équipement ajouté entre dans le rythme du plan ; sorti, déplacé ou d'une autre famille, il n'est
  plus suivi (RG-EQU-02).

## Dates et compteur

- Les passages se comptent depuis une date d'origine, pas de proche en proche : un plan du 31 revient au 31.
- Point de départ au choix : date prévue, ou date de réalisation (comptée à la clôture de l'ordre).
- Calendrier et compteur ensemble : le premier atteint crée l'ordre. Si c'est le compteur, la période repart de ce jour.
- Compteur remplacé : ce qui était déjà parcouru reste compté.
- Un mois à éviter repousse le passage au premier jour du mois suivant qui convient.
- Pour une chambre, l'ordre propose un jour où l'hébergement la prévoit libre, de préférence avant l'échéance.

## Créer, manquer, sauter

- La tâche `prepare_work` passe **toutes les heures** plutôt qu'une fois la nuit : chaque établissement a son fuseau et son heure de
  bascule, et un arrêt du serveur se rattrape. Un numéro de passage unique en base empêche tout doublon (RG-MPR-01).
- Tant que l'ordre précédent est ouvert, rien ne se crée. Un passage n'est compté manqué que **le jour où il était prévu**, et non dès
  l'avance de création : un ordre fini entre-temps laisse le passage suivant se créer. Un travail terminé qui attend sa clôture ne
  compte pas de passage manqué.
- Sauter demande un motif, gardé dans `maintenance_planskip`. Un ordre déjà créé s'annule sur sa fiche, avec un motif aussi.
- Modifier ou arrêter un plan ne touche pas aux ordres déjà créés (RG-MPR-02).
- Un exécutant parti, une équipe vide, un contrat archivé ou un prestataire pour un équipement garanti : l'ordre est créé « à
  planifier », et un responsable décide (RG-EQU-04).
- Une consigne peut demander une photo : l'ordre ne se termine pas sans.

## Contrôles obligatoires

- **Nodinno n'en propose aucun.** La liste, les fréquences et les organismes sont saisis par l'établissement ; la liste applicable en
  RDC reste à confirmer par l'exploitant ou son conseil.
- Seul le dépôt d'un rapport fait avancer l'échéance. L'ordre ne se clôture pas sans lui et ne s'annule pas (RG-MPR-03).
- Repousser une échéance reviendrait à sauter le contrôle : c'est refusé dès qu'un ordre existe ou que la date est passée. L'avancer
  est toujours possible.
- Un contrôle qui ne s'applique plus s'arrête avec un motif tracé.
- Un rapport déposé est figé en base. Non conforme, il porte la date de contre-visite donnée par l'organisme.
- Dépassé, le contrôle reste en tête du tableau technique, pour tous ceux qui le voient ; `maintenance.inspection_overdue` est publié et
  la direction prévenue, une fois.

## Contrats, garanties et alertes

- Trois alertes réglables (60, 30 et 7 jours), une seule fois par palier et par échéance : fin de contrat, contrôle, fin de garantie.
- Un contrat fini reste affiché jusqu'à sa nouvelle date de fin ou son archivage. Même en reconduction tacite, Nodinno ne le
  renouvelle pas de lui-même.
- La fiche d'un équipement montre qui appeler et sous quel délai, sans le montant.

## Droits

- `maintenance_plan.manage` : Responsable technique. `maintenance_contract.view` et `.edit` : Responsable technique et Directeur. Rôles
  modèles en version 52.

## Limites de ce lot

- Les pièces d'un plan sont un texte, repris sur l'ordre ; la réservation en stock, les coûts, le bon imprimé pour le prestataire et le
  respect du préventif viennent avec MT-L5.
- « Visites prévues » est une information du contrat : Nodinno ne les compte pas encore.
- Un compteur ne prévoit pas sa date : la charge à venir ne montre que les passages au calendrier.

## Correction d'un défaut du lot MT-L3

- Un bâtiment ou un étage venu de l'hébergement était pris pour une chambre : un ordre posé dessus faisait échouer la liste des ordres.
  Seule une chambre est maintenant lue et bloquée dans l'hébergement.
