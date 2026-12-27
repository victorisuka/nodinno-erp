# 0094 — Blanchisserie : linge neuf, produits, linge des chambres, uniformes et rapport (lot BL-L4)

Spécifications Maintenance, Blanchisserie et Événements, sections 6.1, 6.2, 6.4, 6.5, 11.3 et 16.2 ; règles RG-LIN-05 et RG-LIN-07.

## Linge neuf et manque

- Un type de linge peut être relié à un article du Stock compté à la pièce. Son entrée dit alors d'où il vient : **d'un dépôt**,
  et le Stock baisse dans la même transaction, ou **déjà dans l'hôtel**, et rien ne sort du Stock (`ORIGINE_OBLIGATOIRE`).
- Annuler une entrée venue du Stock rend les pièces au dépôt.
- Pour la comptabilité, c'est une sortie de stock comme une autre. Charge ou immobilisation : à trancher avec le comptable.
- Quand une sortie fait passer un type sous son besoin, ceux qui approuvent les sorties sont prévenus, une fois par passage.
- Le tableau propose une demande d'achat du linge manquant. Elle suit l'approbation des Achats et reste visible au tableau.

## Produits de lavage

- Un programme donne la dose de chaque produit, par kilo ou par cycle. Aucun programme ni aucune dose n'est fourni.
- Les produits se consomment **à la clôture d'un lot lavé à l'hôtel**. Un prestataire utilise les siens (`PROGRAMME_INTERNE`).
- La dose prévue se propose et se corrige ; un écart ne bloque rien, il paraît au rapport.
- S'il manque un produit au dépôt, la clôture avec ce programme est refusée. Clore sans programme reste possible, et se compte à part.
- Un produit hors du Stock, ou saisi quand le Stock est arrêté, se note sans coût.

## Linge des chambres après le ménage (RG-LIN-07)

- Le PMS publie `housekeeping.finished`. Si `laundry.auto_after_housekeeping` est actif (« non » par défaut), une dotation part
  au sale et une propre arrive, **une seule fois par tâche**.
- Qui termine le ménage dit si le linge a été remplacé : coché d'avance, sauf pour une recouche.
- On ne déplace que ce qui est présent. Un manque s'affiche au tableau ; il ne bloque jamais le ménage.
- Un lieu peut servir un étage. Sans lieu désigné, on prend le seul lieu de cet état ; s'il y en a plusieurs, on ne devine pas.

## Uniformes (6.4)

- Un uniforme se remet à un membre, ou à une personne sans compte, contre une signature à l'écran ou un bon signé sur papier.
- Il reste compté en service, mais appartient à la remise : aucun déplacement ni inventaire ne le reprend (`LINGE_REMIS`).
- Il se rend, s'échange (porté contre propre), ou sort en perte avec l'accord habituel ; une perte refusée le rend à la personne.
- Un compte désactivé qui doit encore un uniforme est signalé dans la liste. Il ne bloque pas la désactivation (11.3).

## Rapport

- Par programme : lots, poids, produits prévus et versés, quantité par kilo, coût. Par type : entrées, sorties par cause, écart
  d'inventaire, coût, lavages, usure estimée (pièces lavées ÷ durée de vie). Un coût inconnu s'écrit « Inconnu », jamais zéro.

## Droits

- Aucune permission ajoutée, donc aucun rôle modèle changé : `linen.move` pour les uniformes et la demande d'achat, `linen.view`
  pour le rapport, `laundry_config.manage` pour les programmes.

## Limites

- Les produits d'un lot clos ne se corrigent plus ; un écart se règle par l'inventaire du Stock.
- Deux bâtiments aux étages de même nom ne se distinguent pas.
- L'usure est une estimation par type : les pièces ne sont pas suivies une par une.
- Les machines à laver sont des équipements du module Maintenance ; un lot ne dit pas dans laquelle il est passé.
