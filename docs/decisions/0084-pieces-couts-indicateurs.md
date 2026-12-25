# 0084 — Maintenance : pièces, prestataires, coûts et indicateurs (lot MT-L5)

Spécifications Maintenance, Blanchisserie et Événements, sections 4.4, 5.3 à 5.5, 14.4 et 16.

## Une pièce sort une fois

- Le geste « ajouter une pièce » porte une clé donnée par l'appareil : renvoyé, il ne sort rien de plus (RG-ODT-06). Le stock tient la
  même règle de son côté, par la source du mouvement.
- `inventory.movements.issue` et `give_back` sont le point d'entrée d'un module qui prend une pièce : sortie refusée si le stock manque
  ou si le dépôt est en inventaire, retour au **coût de sortie** et dans les mêmes lots.
- On dit la quantité vraiment utilisée ; le reste revient au dépôt. Une pièce de plus est une nouvelle ligne.
- Un ordre ne s'annule pas tant qu'une pièce du stock est comptée dessus (`PIECES_A_RENDRE`).
- Sans module Stock, ou pour une pièce achetée dehors, on saisit son nom et son coût s'il est connu.
- Une pièce demande le réseau, même au téléphone : une sortie gardée hors ligne pourrait être refusée des heures plus tard.

## Pièce manquante

- L'ordre crée et envoie une **demande d'achat** ordinaire, qui suit le circuit des Achats ; il faut aussi `purchase_request.create`.
- À la livraison, le demandeur est prévenu par les Achats, les autres exécutants par la maintenance (`purchasing.goods_received`).
- L'ordre ne change pas d'état de lui-même : la mise en attente « pièce » et la reprise restent des gestes.

## Coût d'un ordre

- Main-d'œuvre (temps passé × taux horaire), pièces (coût de sortie, retours déduits), prestataire. Exemple de la spécification, tenu
  par un essai : 1 h 30 à 6, une pièce à 18, un prestataire à 40 = 67.
- **Aucun taux horaire par défaut** (choix N8) : sans lui, le temps reste « sans prix » et le total se dit incomplet. Rien ne s'estime.
- Le prestataire : un montant saisi, ou la part d'une facture des Achats bonne à payer ou payée, hors taxe récupérable, dans la devise
  de l'établissement au taux de la facture. Une facture partagée entre plusieurs ordres n'est jamais dépassée.
- À la clôture, coûts et taux sont copiés sur l'ordre et ne bougent plus (RG-MPR-04), figés en base.
- Aucune écriture comptable (M5) : la sortie de stock et la facture sont déjà comptabilisées par leur module.
- « À étudier comme immobilisation », cochée à la clôture : ceux qui tiennent les immobilisations sont prévenus ; ils décident.
- `maintenance.work_order_closed` passe en version 2, avec les coûts et cette mention.

## Bon du prestataire

- PDF : lieu, équipement, travail, sécurité, points à vérifier, zones à remplir et à signer. Ni prix, ni nom de client.

## Indicateurs

- Sans mesure, un indicateur reste vide : zéro voudrait dire « tout de suite ».
- **Prise en charge** : du signalement au début du travail. Une demande ajoutée à un travail déjà commencé ne compte pas.
- **Réparation** : du début à la fin des ordres correctifs, moins les attentes, y compris le temps entre la fin et un renvoi.
- **Préventif** : un passage manqué compte comme dû et pas fait ; un passage sauté avec un motif se montre à part ; un travail dû ce
  jour et encore ouvert n'est pas en retard.
- **Nuits perdues** : `maintenance_blockedperiod` garde les périodes que l'hébergement a vraiment acceptées. Deux ordres sur une même
  chambre ne la perdent qu'une fois ; une nuit se compte une fois passée.
- **Coût par équipement** : dans la période et depuis le début, à côté d'une valeur d'achat saisie sur la fiche.
- **Pannes répétées** : trois ordres correctifs ou plus dans les 90 jours avant la fin de la période.

## Droits

- `maintenance_report.view` : Directeur et Responsable technique (rôles modèles en version 53). Un technicien ne voit aucun coût. Ajouter
  ou retirer un montant de prestataire demande `work_order.close`.

## Limites de ce lot

- Les attentes d'avant cette mise à jour ne sont pas connues : la durée de réparation des anciens ordres les contient. Une chambre déjà
  bloquée ce jour-là compte depuis la date demandée ; les blocages déjà levés ne sont pas repris.
- Les ordres clôturés avant ce lot n'ont pas de coût : ils sont comptés « avec une part sans prix ».
- Le coût d'un technicien est un seul taux par établissement, sans majoration de nuit ni taux par personne.
- Les pièces prévues par un plan restent un texte ; rien n'est réservé en stock.
- Pas d'export Excel des indicateurs : la page s'imprime.
