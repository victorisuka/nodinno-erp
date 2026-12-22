# 0039 — Comptage par coupure et rapport de caisse

## Choix

- **Comptage par coupure** : à la fermeture, le caissier saisit le nombre de chaque coupure ; le
  total se calcule. Le reste va dans « pièces et autres ». Une session fermée garde le détail
  (`CashCount.denominations`) ; il ne peut pas dépasser le montant compté (`COMPTAGE_INCOHERENT`).
- **Coupures proposées** : USD, CDF et EUR, dans le code (`cash.FACES`). Une autre devise se compte
  en un seul montant. Un tiroir vide se déclare par un zéro : un champ oublié ne compte pas zéro.
- **Rapport de caisse** en PDF, en français, document interne : du fonds de départ à l'écart par
  devise, coupures, encaissements hors tiroir, motif de l'écart, cadres de signature du caissier et
  du responsable, puis tous les mouvements.
- **Seulement une fois la session fermée** : avant, il montrerait l'attendu que le comptage à
  l'aveugle cache. Rien n'est conservé, les données sont figées ; la validation s'y ajoute ensuite.
- **Droits** : le caissier voit ses sessions ; `cash.validate` les montre toutes et suffit
  désormais pour les lire. Le rôle Comptable, qui n'a pas `cash.use`, ne pouvait pas ouvrir l'écran
  « Caisses à valider ».

## Limites connues

| Sujet | Suite |
|---|---|
| Liste des coupures modifiable par l'organisation | à planifier si demandé |
| Coupures du fonds de départ à l'ouverture | à planifier si demandé |
| Hors tiroir : total encaissé, sans déduire les remboursements par carte ou virement | à planifier |
