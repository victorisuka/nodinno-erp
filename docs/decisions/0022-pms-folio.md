# 0022 — PMS, lot P-L6 : folio, charges et facturation via le Socle

## Choix

- **Folio** (`pms_folio`) : un folio principal ouvert à l'arrivée au nom du client ;
  d'autres folios se créent pour un autre payeur (client du Socle), avec un **routage** par
  sorte de charge (nuitées, suppléments, services, ajustements). Un folio facturé est fermé
  (RG-FOL-04) : une charge suivante ouvre un nouveau folio au nom du client.
- **Charge** (`pms_charge`) : montants déjà calculés, taxes comprises (code, nom, sorte,
  mode, taux, montant). **Immuable** : la base refuse toute mise à jour et toute
  suppression (déclencheur), la correction est une charge inverse avec motif (RG-FOL-02).
  Une nuitée par séjour et par nuit, une correction ou un transfert par charge et par folio
  (index uniques, RG-CLO-02, RG-FOL-05).
- **Nuitées** : postées au prix copié sur la réservation, à la demande (« nuitées échues »)
  et au départ ; la clôture de journée (P-L8) les postera chaque nuit. Le folio qui les
  recevra montre aussi celles qui restent à poster, et l'encaissement propose le total.
- **Services et ajustements** : libellé, quantité, prix hors taxe, famille de vente ; taxes
  calculées par le Socle à la date d'exploitation. Un montant négatif exige un motif.
- **Suppléments d'arrivée anticipée et de départ tardif** (7.2) : pourcentage d'une nuit,
  paramètres `pms.early_check_in_percent` et `pms.late_check_out_percent` (0 par défaut),
  postés une seule fois avec l'accord du client.
- **Transfert** (RG-FOL-03) : charge inverse sur le folio d'origine, copie sur l'autre ; le
  total du séjour ne change pas.
- **Solde** : charges moins encaissements encore libres du folio (origine `folio`) ; le
  folio principal compte aussi les acomptes de la réservation (décision B5). Devises
  converties par le Socle.
- **Facture** (décision B4) : `invoices.create_from_lines` crée un brouillon
  **précalculé** (lignes, totaux et taxes copiés) que l'émission ne recalcule pas ; il ne se
  modifie pas (`FACTURE_PRECALCULEE`). Une charge annulée et son inverse sur le même folio
  n'y figurent pas. Les encaissements libres sont affectés aussitôt.
- **Départ** (RG-SEJ-03, workflow 12.4) : nuitées postées, solde nul exigé ; sinon
  `SOLDE_NON_NUL`, ou départ non soldé autorisé par la permission
  `stay.unpaid_departure` avec motif (journalisé). Chaque folio ouvert est facturé ; un
  solde dû reste une créance du payeur au Socle.
- Permissions `folio.view`, `folio.post`, `folio.transfer`, `stay.unpaid_departure`
  (sensible). Rôles modèles version 13 : Réception (folio), Directeur (folio et départ non
  soldé).
- Événement `charge.posted` (producteur `pms`).

## Limites connues

| Sujet | Lot |
|---|---|
| Postage nocturne des nuitées | P-L8 (clôture) |
| Plafond de crédit du payeur (RG-FOL-07), envoi vers un compte société | P-L9 |
| Catalogue d'articles (minibar, parking…) à prix fixe | avec le POS |
| Consommations POS imputées sur la chambre | POS |
| Fiche d'enregistrement (PDF, signature) | à planifier |
| Folio négatif (trop-perçu) : à corriger avant facture | — |
