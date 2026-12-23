# 0059 — Achats : spécifications et adaptations D1 à D9

Spécifications : `docs/specs/nodinno-erp-purchasing-specifications.docx`, fournies par le porteur du projet.
Adaptations et ordre des lots validés le 23 décembre 2026.

## Adaptations

| Réf. | Constat | Décision |
|---|---|---|
| D1 | Le Stock sait déjà entrer, corriger et valoriser. | Réutiliser ses services ; il manque le lien réception ↔ entrée et le retour au coût d'origine. |
| D2 | L'article porte déjà une unité d'achat. | Elle reste la valeur proposée ; chaque fournisseur peut avoir son conditionnement. |
| D3 | Le Stock ne suit pas la péremption, que la réception demande. | Petit lot « Péremption » dans le Stock, juste avant A-L4. Livré : décision 0063. |
| D4 | L'approbation à plusieurs étapes servira à d'autres modules. | Composant commun, dans le CORE. |
| D5 | Les taxes de vente ne disent pas si une taxe est récupérable. | Taxes d'achat à part, « récupérable ou non » ; aucun taux inventé. |
| D6 | « Service » (cuisine, bar…) n'existe pas. | Liste modifiable par établissement. |
| D7 | Le module Comptabilité n'existe pas. | Règlements notés à la main ; contrôle de la période close plus tard. |
| D8 | Aucun rôle d'acheteur. | Rôle modèle « Acheteur ». |
| D9 | Achat direct au marché. | Gardé, avec un plafond et une photo du reçu ; il sort de la caisse par le Socle. |

## Lots

| Lot | Contenu |
|---|---|
| A-L1 | Fournisseurs, articles fournis, prix convenus, import (décision 0060) |
| A-L2 | Approbation |
| A-L3 | Commandes, versions, PDF, envoi |
| Stock | Péremption (livrée, décision 0063) |
| A-L4 | Réceptions |
| A-L9 | Achat direct |
| A-L5 | Suivi et rapports |
| A-L6 | Demandes d'achat |
| A-L7 | Factures fournisseurs et rapprochement |
| A-L8 | Retours et avoirs |

## À fournir

Avant A-L3 : paliers et étapes d'approbation, taxes d'achat et leurs taux. Avant A-L4 : taxes récupérables
(comptable), tolérances de quantité.
