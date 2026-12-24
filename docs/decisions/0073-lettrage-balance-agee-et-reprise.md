# 0073 — Tiers, lettrage, balance âgée et reprise des soldes (lot C-L4)

Spécifications Comptabilité, sections 4.1 (étape 5), 6.5, 7.4, 8 et 14.2 ; suite des décisions 0070 à 0072.

## Lettrage (`/lettrage`)

- Un lettrage relie des **parts de lignes** d'un même compte et d'un même tiers. Il est toujours équilibré, au centime
  (déclencheur différé). Un acompte solde une part de la facture ; le reste dû est ce qu'aucun lettrage ne couvre. « Partiel »
  ou « complet » se calcule, ne se stocke pas.
- Un lettrage ne se modifie pas : il se défait avec un motif, et reste dans l'historique. Numéroté par compte, affiché en lettres.
- Seules les écritures **validées** se lettrent.
- **Automatique à la validation.** Chaque ligne de tiers porte sa pièce (la facture ou le paiement suivi), couverte par
  l'empreinte de l'écriture. Une ligne défaite par une personne n'est plus lettrée d'office.
- Les ventes regroupées des clients de passage portent une pièce par jour de facture : elles se lettrent par journée.
- L'acompte (4191) suit son paiement : il se solde quand il est affecté à la facture.
- Le reste se propose, dans cet ordre : même référence, même montant, somme exacte. Une personne confirme toujours.
- Une écriture et son négatif, ou son extourne, se lettrent ensemble ; ce lettrage ne se défait pas.
- Corriger une écriture défait ses lettrages. Une écriture d'écart ne se corrige pas : on délettre.
- On ne délettre pas un règlement d'un mois scellé.

## Écarts

- **Change** : des lignes de même devise se compensent dans cette devise. La différence en monnaie légale est comptée aussitôt,
  au compte de la règle publiée (656 et 756 proposés, à confirmer).
- **Règlement** : solder avec un petit écart n'est possible que sous `accounting.settlement_tolerance`. Le défaut est **0** : aucun
  seuil n'est supposé. Comptes proposés : 658 et 758.
- Sans règle publiée, la validation aboutit quand même : les lignes restent à lettrer. Un nouvel essai a lieu chaque nuit.
- Délettrer annule l'écriture d'écart par son négatif.

## Balance âgée (`/balance-agee`)

- Clients (41) ou fournisseurs (40, 48), à toute date, par établissement. Tranches : non échu, 1 à 30, 31 à 60, 61 à 90, plus de 90 jours.
- Le retard part de l'échéance ; sans échéance, de la date de la pièce.
- Un règlement non affecté a sa colonne, « À rapprocher » : il ne diminue aucune tranche. Le total reste celui de la balance.
- Le brouillard n'y est pas ; l'écran dit combien de lignes manquent.

## Fiches du Socle

Le nom du tiers suit la fiche client. Deux clients fusionnés : le tiers absorbé est archivé et désigne l'autre ; ses écritures ne changent
pas, mais les deux se lettrent et se lisent ensemble. Client anonymisé : le nom du tiers l'est aussi.

## Reprise des soldes (`/comptabilite`)

- Après l'activation, car elle fige la monnaie. Deux fichiers CSV : balance générale, et détail des tiers facture par facture.
- **Contrôler puis importer** : balance équilibrée, comptes connus, détail égal à chaque compte collectif. Rien n'est écrit sinon.
- L'import crée **un seul brouillard**, au journal des à-nouveaux, au premier jour tenu. Une autre personne le valide. Un nouvel import
  remplace le brouillard ; une reprise validée doit d'abord être corrigée.
- Un tiers est relié par son code au client du Socle ou au fournisseur. Une facture reconnue par son numéro se lettrera seule.
- Charges et produits : refusés si la reprise commence avec l'exercice, sinon un service est exigé.

## Limites et suites

- Les écritures validées avant ce lot n'ont pas de pièce sur leurs lignes et sont immuables : elles passent par les propositions.
- Après la mise à jour, proposer, tester puis publier les quatre règles d'écart.
- Reporté : achats et stock (C-L5) ; créances douteuses et dépréciations (C-L9) ; immobilisations reprises (C-L10).
