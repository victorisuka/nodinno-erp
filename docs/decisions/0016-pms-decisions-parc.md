# 0016 — PMS : décisions B1 à B9 et lot P-L1 (parc de chambres)

Spécifications : `docs/specs/nodinno-erp-pms-specifications.docx`. Décisions P1 à P9 du
document reprises telles quelles.

## Décisions validées avant le développement

| Réf. | Décision |
|---|---|
| B1 | Codes en anglais comme le CORE et le Socle : routes `/api/v1/pms/room-types`…, permissions `room.block`… ; interface en français. Codes publiés avant le module gardés (`reservation.*`, `room.view/create/edit`, `stay.check_in/check_out`). |
| B2 | `reservation.delete` ne supprime qu'une option jamais confirmée (RG-PMS-02). |
| B3 | Date d'exploitation : enregistrée par le PMS et avancée par la clôture ; les pièces du Socle restent datées du jour calendaire de l'établissement. |
| B4 | Facture du folio émise par le Socle depuis des lignes déjà calculées (taxes postées), sans recalcul. |
| B5 | Paiement pendant le séjour : acompte du Socle rattaché au folio, affecté automatiquement à la facture. |
| B6 | Identité des occupants : pièces chiffrées et auditées du client dans le Socle, pas de copie PMS. |
| B7 | Module `demo` retiré après P-L3. |
| B8 | Imputation chambre (POS) et signalements (Maintenance) : côté PMS seulement, par services et événements. |
| B9 | Plan des lots P-L1 à P-L10 ; premier hôtel après P-L8. |

## Correspondance des permissions (spécification → code)

| Spécification | Code |
|---|---|
| pms.parc.gerer | `room.create`, `room.edit` (types et chambres) |
| pms.chambre.bloquer | `room.block` |
| lecture du parc | `room.view` |

## Lot P-L1 : choix

- **Application `apps/pms`** avec son manifeste ; la déclaration provisoire du catalogue est
  retirée, les codes publiés sont repris à l'identique.
- **Équipements** : catalogue de l'organisation (`pms_amenity`), créé à l'activation du
  module (rejouable) ; types et chambres ne stockent que des codes vérifiés.
- **Types** : code non modifiable (il identifie le type sur les tarifs et réservations),
  capacité adultes, enfants et totale contrôlée, lits pour l'affichage. Quantité vendable
  calculée (chambres actives). Un type s'archive, jamais supprimé, et seulement quand aucune
  chambre active n'en est (RG-PAR-03, RG-PAR-04).
- **Chambres** : numéro unique dans l'établissement (RG-PAR-01), regroupement par bâtiment
  puis étage, équipements ajoutés ou retirés par rapport au type. La propreté est stockée
  (inspectée à la création) ; l'occupation se calculera avec les séjours (P8).
- **Type daté** (RG-PAR-02) : historique `pms_roomtypeperiod`, jamais rétroactif ; un
  changement peut être programmé pour une date future et s'applique quand elle arrive. La
  base refuse deux types sur une même nuit (contrainte d'exclusion).
- **Chambres communicantes** : paires du même établissement, jamais une chambre avec elle-même.
- **Mise hors service** : motif, début (pas dans le passé), fin facultative ; la base refuse
  deux périodes qui se chevauchent. Les réservations et séjours en conflit (lots P-L3, P-L5)
  s'inscrivent dans `rooms.BLOCK_CONFLICTS` et bloquent la validation (RG-PAR-05).
  **Remise en service** : une période pas encore commencée disparaît ; une période en cours
  se termine aujourd'hui et la chambre passe à « sale » jusqu'au contrôle.
- Permission nouvelle `room.block` (sensible). Rôles modèles version 9 : Directeur
  `room.block`, Réceptionniste `room.view`.

## Reste à faire

| Sujet | Lot |
|---|---|
| Conflits avec réservations et séjours pour la mise hors service et l'archivage | P-L3, P-L5 |
| Photos des types (fichiers) | avec un antivirus (décision A6 du Socle) |
| États de propreté et tâches de ménage | P-L7 |
