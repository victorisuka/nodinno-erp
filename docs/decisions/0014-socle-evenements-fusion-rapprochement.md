# 0014 — Socle partagé, lot L7 : événements, fusion, rapprochement, certification

## Événements métier publiés (décision S8, section 11.3)

- **Dans le CORE**, car tout module en publiera : `core_domainevent` (identifiant unique de
  l'événement, type, version de schéma, producteur, date, contenu complet, corrélation) et
  `core_eventdelivery` (une ligne par lecteur abonné). Distinct de `core_outboxevent`, qui ne
  sert qu'à rafraîchir les écrans (dédoublonné, purgé après un jour, sans contenu).
- `domain_events.publish(type, contenu, producer=…)` s'appelle **dans la transaction du
  fait** : un fait annulé ne publie rien. Un événement publié ne se modifie ni ne se supprime
  (déclencheur) ; il est conservé.
- **Lecteurs** déclarés dans les manifestes (`Subscription(événement, lecteur, "module:fonction")`).
  Livraison par Celery après validation, puis rejouée chaque minute (`celery beat`) avec un
  délai croissant (1, 2, 4… minutes, au plus 6 h) jusqu'à ce que le lecteur l'accepte sans
  erreur. Le lecteur doit être idempotent par l'identifiant d'événement.
- **Aucun lecteur n'existe encore** (Comptabilité, CRM à venir) : les événements s'accumulent,
  consultables dans « Événements publiés » (`/api/v1/events`, permission `audit.view` sur
  toute l'organisation).
- Événements du Socle (codes anglais, décision A1) : `customer.created`, `customer.merged`,
  `invoice.issued`, `credit_note.issued`, `payment.validated`, `payment.allocated` (ajouté :
  le lettrage en a besoin), `payment.reversed`, `payment.refunded`, `cash_session.validated`,
  `gift_card.sold`, `gift_card.used`, `exchange_rate.changed`. Les pièces portent totaux,
  taxes par code et totaux hors taxe par famille ; les encaissements, le moyen, son compte
  comptable et le taux : de quoi produire les écritures sans relire les tables.
- Le **code d'un bon cadeau** ne figure jamais dans un événement : c'est un titre au porteur.

## Fusion de clients (section 3.3, workflow 9.6, RG-CLI-06 et 08)

- Paires suggérées (même téléphone, e-mail, pièce d'identité, ou nom et date de naissance) ;
  choix **champ par champ** ; le choix par défaut garde la fiche conservée, complétée par
  l'autre là où elle est vide. Personne et société ne se fusionnent pas ; le client de
  passage non plus.
- Factures, encaissements, bons, contacts (sans doublon), adresses, pièces d'identité,
  exonérations et rattachements de société passent à la fiche conservée. Les pièces émises
  gardent leur copie figée du client (RG-CLI-05).
- La base, qui fige le client des pièces émises, n'accepte ce changement **que vers la
  fiche dans laquelle l'ancien client a été fusionné** (déclencheurs mis à jour).
- La fiche fusionnée reste lisible et renvoie vers la conservée ; l'audit garde l'ancien
  numéro ; événement `customer.merged`. Permission `customer.merge` (Directeur).
- `customers.MERGE_HANDLERS` permettra au PMS de reporter ses réservations.

## Rapprochement (section 6.5, EF-SOC-11, E58)

- Import d'un **relevé CSV** (date ; montant ; référence ; libellé, séparateur `;` ou `,`,
  virgule décimale acceptée, 2 Mo et 5 000 lignes au plus) pour un moyen de paiement
  (virement, chèque, carte, mobile money). Le fichier n'est pas conservé : seules ses lignes.
- **Pointage automatique** quand la référence et le montant concordent ; sinon pointage
  manuel parmi des suggestions (montant puis date les plus proches). Un montant différent est
  pointé **en écart**, visible. Un encaissement n'est pointé qu'une fois (index unique) ; on
  peut dépointer (audité). Une ligne importée garde date, montant et référence (déclencheur).
- Permission `payment.reconcile` (Comptable).

## Certification (RG-FAC-13)

- Adaptateur choisi par `DJANGO_CERTIFICATION_ADAPTER` (chemin d'une classe) ; **vide par
  défaut** tant que l'obligation en RDC n'est pas confirmée. `SimulatedAdapter` sert au
  développement et aux tests.
- Activée : la pièce émise est « en attente de certification » ; une tâche la transmet, rejouée
  automatiquement (8 fois, délai croissant). Réponse positive : identifiant officiel, puis
  le PDF qui le porte. Avant, le PDF est refusé (`FACTURE_NON_CERTIFIEE`) : la pièce ne part
  pas. Échec définitif ou tentatives épuisées : état « échec », signalé sur la fiche, avec
  un bouton pour relancer.

## Rôles modèles (version 8)

Comptable : `payment.reconcile` ; Directeur : `customer.merge`.

## Reste à faire

| Sujet | Où |
|---|---|
| Premiers lecteurs : écritures comptables, CRM | Comptabilité, CRM |
| Connecteurs bancaires et opérateurs mobile money (au lieu du CSV) | plus tard |
| Adaptateur réel de facture normalisée (RDC) | après décision du comptable |
| Durée de conservation des événements | avec la politique de conservation |
