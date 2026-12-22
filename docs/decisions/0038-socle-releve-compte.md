# 0038 — Relevé de compte client en PDF

## Choix

- **Relevé** d'un client, pour un établissement et une période : par devise, solde précédent,
  factures, avoirs, paiements, remboursements, totaux et solde. Jamais de conversion d'une devise
  à l'autre. Sans date de début, tout l'historique ; sans date de fin, jusqu'à aujourd'hui.
- **Factures à régler** avec échéance et retard, si la période va jusqu'à aujourd'hui : ce qui reste
  dû ne se connaît pas à une date passée.
- **Le solde est toujours celui du compte client** (testé). Trois écarts de l'ancien relevé à
  l'écran sont corrigés :
  - une facture réglée par un autre client (une société pour son employé) restait due chez l'un et
    en crédit chez l'autre ;
  - une facture réglée dans une autre devise restait due ;
  - la vente d'un bon cadeau apparaissait comme un crédit.
  Les deux premiers cas ont leur ligne « Paiement affecté ».
- Dates au fuseau de l'établissement.
- **Langue** : comme les relances (0037), entièrement en français ou en anglais. Modèle de document
  `releve`, facultatif ; à défaut, en-tête, couleur et coordonnées bancaires du modèle de facture.
- **Rien n'est conservé** : le relevé se refait depuis les pièces, qui ne changent pas. Même
  permission que le compte client (`customer.view`).
- Pas de relevé pour le client de passage (`RELEVE_IMPOSSIBLE`) : il réunit plusieurs personnes.

## Limites connues

| Sujet | Suite |
|---|---|
| Envoi du relevé par e-mail, avec suivi | à planifier si demandé |
| Un relevé par établissement, pas pour tout le groupe | à planifier si demandé |
| Séjours en cours non facturés absents du relevé | voulu : seules les pièces comptent |
