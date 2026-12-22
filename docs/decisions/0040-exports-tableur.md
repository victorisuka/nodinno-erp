# 0040 — Exports vers un tableur

## Choix

- **Quatre classeurs `.xlsx`**, chacun sur une période et un établissement :
  - factures et avoirs émis, détail des taxes, lignes (`invoice.view`) ;
  - encaissements, remboursements et contrepassations, affectations (`payment.view`) ;
  - sessions de caisse fermées et leurs mouvements (`cash.validate`) ;
  - rapport d'exploitation : journées clôturées, types, familles, sources, non-présentations,
    soldes à ce jour (`report.view`).
- **Pas de nouvelle permission** : l'export montre ce que l'écran montre déjà. Chaque export laisse
  une trace dans l'audit (qui, quelle période, combien de lignes).
- **Fichier `.xlsx` écrit par `core/services/spreadsheet.py`**, sans dépendance : vrais nombres et
  vraies dates, donc pas de virgule ou de point à corriger comme en CSV ; un texte qui commence par
  « = » reste un texte. Vérifié dans Excel.
- **Montants dans leur devise**, jamais convertis ; à côté, la contre-valeur au taux déjà figé sur la
  pièce. Avoirs, remboursements et contrepassations sont négatifs : les sommes sont justes, devise
  par devise. Les brouillons sont absents.
- Dates et heures au fuseau de l'établissement. Au-delà de 20 000 lignes par feuille, l'export est
  refusé (`EXPORT_TROP_GRAND`), jamais tronqué.
- Le rapport d'exploitation reprend les calculs de l'écran, sur les journées figées.

## Correction associée

Les nuits d'une réservation étaient figées sans le type ni le mode de leurs taxes. Une facture
mêlant nuitées et services pouvait donc montrer deux lignes pour la même TVA ; les montants étaient
justes. Le type et le mode sont maintenant copiés, et retrouvés pour les nuits déjà réservées. Les
factures déjà émises ne changent pas.

## Limites connues

| Sujet | Suite |
|---|---|
| Écritures comptables (comptes, journaux) | module Comptabilité ; colonnes à valider par le comptable |
| Export pour tout le groupe, ou programmé par e-mail | à planifier si demandé |
| Export des clients | à planifier si demandé (données personnelles) |
