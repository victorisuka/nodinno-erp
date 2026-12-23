# 0070 — Comptabilité : dossier, plan, journaux et périodes (lot C-L1)

Spécifications Comptabilité, sections 3 à 5. Adaptations K1 à K9 validées par le porteur du projet.

## Adaptations aux spécifications

| Code | Décision |
|---|---|
| K1 | Le plan SYSCOHADA est importé d'un fichier remis par le comptable. L'application n'en livre aucun et ne le dit jamais « officiel » d'elle-même |
| K2 | Les événements des ventes et de la caisse sont complétés au début de C-L3, ceux des achats en C-L5 |
| K3 | Nouveaux événements : bon cadeau expiré (C-L3), mouvement de stock valorisé (C-L5) |
| K4 | Un restaurant sans PMS regroupe ses ventes de passage au changement de journée d'exploitation |
| K5 | Quand la Comptabilité est active, une facture d'achat n'est « payée » que par un ordre de paiement (C-L5) |
| K6 | La date de fermeture des livres est déposée dans le CORE : le Socle la lit sans connaître la Comptabilité |
| K7 | Les services comptables sont tenus par dossier et reliés aux services des achats |
| K8 | La partition des lignes d'écriture est reportée |
| K9 | Une action ou un état qui porte sur toute la société exige le droit dans tous ses établissements où elle a lieu |

## Dossier (`/comptabilite`, `ledger.manage`)

- **Un dossier par entité juridique.** L'établissement choisi en haut de l'écran le désigne ; une seule route suffit.
- En préparation, tout se corrige. L'activation exige un plan et un premier exercice, fige la monnaie (contrôlé aussi en
  base) et ouvre les mois déjà commencés.
- Un établissement de la société sans le module, ou l'absence de journal de trésorerie, sont signalés sans bloquer.
- Les étapes 4 et 5 de l'assistant (correspondances, soldes d'ouverture) s'affichent « Bientôt » : lots C-L3 et C-L4.
- Aucune règle fiscale n'est renseignée ; l'écran le dit.

## Plan de comptes (`/plan-comptable`)

- Import CSV simulé, puis confirmé. Une ligne en erreur est signalée et laissée de côté ; les autres entrent. Titres de
  classe et classe 9 sont ignorés.
- Un second import corrige les comptes tant que le dossier est en préparation. Une fois actif, il ajoute les nouveaux
  comptes et signale les autres « différents », sans y toucher.
- Un compte ajouté prolonge un compte existant et en reprend la nature et les réglages. Numéro et dossier ne changent
  jamais ; l'intitulé d'un compte importé non plus. Un compte subdivisé ne reçoit plus d'écriture.
- Nature proposée : classes 1 à 5 bilan, 6 charge, 7 produit, 8 selon la parité. **La règle de la classe 8 et les réglages
  proposés (collectif, lettrable) sont à confirmer par le comptable** ; le fichier peut les imposer.
- L'intitulé n'existe que dans une langue pour l'instant.

## Journaux (`/journaux-comptables`)

- Les journaux uniques naissent avec le dossier. Banque, caisse et monnaie électronique se créent un par un, chacun avec
  son compte de classe 5. Code, type et dossier ne changent plus.

## Exercices et périodes (`/exercices`)

- L'exercice est l'année civile. Une société nouvelle part de sa date de création, avec prolongation possible jusqu'à la
  fin de l'année suivante si elle est créée au second semestre.
- Une société qui arrive en cours d'année tient ses livres à partir d'un mois donné ; les mois précédents ne sont pas créés.
- Douze mois et une période d'inventaire. Un mois s'ouvre seul à son premier jour (tâche horaire). Deux exercices ouverts
  au plus.
- Fermer : dans l'ordre, après contrôles. Un point bloquant empêche ; un avertissement se justifie, et le motif est gardé.
- Rouvrir : un motif, **deux personnes différentes** (contrainte en base). Les périodes suivantes fermées sont à recontrôler.
- Une période fermée refuse une facture du Socle datée dedans (`PERIODE_FERMEE`).

## Rôles

- Nouveaux rôles modèles : **Chef comptable**, et **Expert-comptable externe** dont l'affectation exige une date de fin
  (`DATE_FIN_OBLIGATOIRE`). Le champ est offert à tous les rôles. Le Comptable garde la saisie.

## Reporté

- Double authentification obligatoire pour valider et fermer : C-L2, avec les écritures.
- Contrôles de fermeture sur les brouillons, la caisse et la banque : avec les lots qui les créent.
- Clôture définitive, délais légaux, alerte du système minimal, postes des états financiers : C-L6.
