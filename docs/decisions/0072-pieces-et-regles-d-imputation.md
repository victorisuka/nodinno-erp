# 0072 — Pièces reçues, règles d'imputation et anomalies (lot C-L3)

Spécifications Comptabilité, sections 6.2, 6.3, 7, 14.1, 15.5 et 18 ; suite des décisions 0070 et 0071. Les schémas
7.2 à 7.4 ont été validés par le comptable (accord rapporté par le porteur du projet le 23 décembre 2026).

## Des événements complets

- Les modules ne connaissent pas la comptabilité. Ils publient ce qui s'est passé, avec tout ce qu'il faut pour le compter :
  client, familles, taxes, devise, taux, date d'exploitation, affectations. Ces événements portent la version 2.
- Un événement d'avant ce lot n'a pas ce contenu : il arrive en anomalie (`CONTENU_INCOMPLET`) et s'écarte par lot.
- L'événement est immuable et reste la preuve : la pièce le désigne, elle n'en copie pas le contenu.
- Un seul fichier traduit les événements (`services/integration.py`). Une affectation faite pendant le paiement n'est
  comptée qu'avec lui ; une facture de folio dit que ses charges sont déjà comptées.

## Une pièce, une écriture (`/pieces-comptables`)

- Une pièce par événement (contrainte d'unicité) : le recevoir deux fois ne compte rien de plus.
- États : en attente du regroupement, comptabilisée, en anomalie, écartée. Une pièce comptabilisée est figée ; aucune ne se
  supprime (déclencheurs).
- L'écriture naît en brouillard, ou validée si le journal le prévoit. Elle ne se modifie pas à la main ; validée, elle se
  corrige comme les autres.
- Avoirs, remboursements et contre-passations : montants négatifs, jamais regroupés. Un avoir arrivé avant sa facture attend,
  puis se compte seul.
- Pièce d'un mois fermé : comptée au premier jour ouvert, marquée tardive. Pièce d'avant la reprise : écartée d'office.
- **Regroupement** des clients de passage seulement : ventes par jour et point de vente, encaissements par jour et moyen,
  une fois la journée finie. Un client identifié n'est jamais regroupé. Une pièce sans règle ne bloque pas son groupe.
- Anomalie : une alerte quand la file se remplit, un rappel après deux jours. On corrige la cause puis on rejoue ; écarter
  exige un motif et un droit à part.
- Chaque nuit, et à l'activation, le module reçoit ce qui manque. L'écran compare sur sept jours ce qui est émis et reçu.

## Règles (`/regles-imputation`)

- Une règle vaut pour un cas (vente, taxe, paiement…) et des conditions : taxe, moyen, famille, établissement. La plus
  précise l'emporte, dans cet ordre de priorité.
- Les règles proposées suivent les schémas validés. Un compte absent du plan se complète plus tard par le même bouton.
- **Tester puis publier.** L'essai montre l'écriture des dernières pièces avant et après. Une autre personne publie, avec
  double authentification. La version publiée est figée ; la suivante vaut à partir de sa date, sans toucher au passé.
- Le compte d'un moyen de paiement est celui de sa fiche ; sinon celui de la règle de trésorerie.
- Aucune règle de repli : sans règle, la pièce est en anomalie. Aucun taux n'est estimé non plus.
- Écart d'arrondi entre devises : une ligne à part, dans la limite d'une unité par conversion ; au-delà, anomalie.

## Fermer un mois

Bloquent désormais : pièces en anomalie ou en attente, journées hôtelières non clôturées, sessions de caisse non validées, et
écart entre les charges non facturées des folios et leur compte (4181).

## Laissé au comptable

Sans compte, donc non publiable : pénalités d'annulation et leur taxe, taxe de séjour, dette des bons cadeaux, dépenses de
petite caisse. À préciser aussi : sous-compte des pourboires (42), articles offerts, comptes de liaison 18, bons expirés.

## Reporté

Écart de change au règlement et lettrage (C-L4), versement de la carte et du mobile money par la banque (C-L7), achats et
stock (C-L5), condition par type de client, paiement des commissions d'agence.
