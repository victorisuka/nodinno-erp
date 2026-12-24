# 0076 — Banque, monnaie électronique et déclarations de taxe (lot C-L7)

Spécifications Comptabilité, sections 9.1 à 9.3 et 10 ; suite des décisions 0070 à 0075.

## Relevés (`/rapprochement-bancaire`)

- Import CSV seulement. **Aucun format de banque n'est supposé** : on associe les colonnes une fois, le modèle est gardé avec le
  compte. Une ligne illisible arrête l'import et donne son rang. Une colonne « Frais » produit une opération à part.
- Un même fichier ne s'importe qu'une fois. Les relevés d'un compte se suivent : dates sans chevauchement, solde de départ égal au
  solde final d'avant, lignes égales à la différence des soldes.
- Le solde de départ du tout premier relevé est une ligne à pointer, face à la balance d'ouverture.
- Un relevé reste dans la devise de son compte. Numéro de compte chiffré ; seuls ses quatre derniers signes s'affichent.

## Pointage

- Plusieurs lignes contre plusieurs lignes, **toujours de même montant** : la base le vérifie aussi (déclencheur différé). Un écart
  se compte par une écriture, il ne s'efface pas.
- Propositions en trois niveaux : même référence et même montant sans autre réponse possible (sûre), même montant à cinq jours
  (probable), le reste (à vérifier). Le solde de départ se propose
  avec toutes les écritures d'avant, si leur total est le même. Seules les premières se pointent en un geste, ou à l'import si le paramètre
  `accounting.bank_auto_match` est activé ; il ne l'est pas au départ.
- Dépointer exige un motif et laisse une trace. Une écriture pointée ne se corrige pas sans dépointage.

## Écriture depuis une ligne

- Frais, intérêts, virement interne, versement de cartes. Elle naît pointée, en brouillard : une personne qui a le droit de valider
  la relit. La dépointer supprime ce brouillard.
- Un versement de cartes solde le compte 515 pour le montant **brut** ; la commission va en charge. Les encaissements choisis se
  lettrent à la validation. Les comptes 513, 515 et 585 se lettrent toujours, même dans un plan importé avant ce lot.
- Un règlement de client ne se saisit pas ici : il passe par le Socle, seule source des encaissements.

## État de rapprochement

- L'écart est ce qui reste une fois retirées les opérations en suspens de chaque côté. L'état s'arrête à écart nul, avec une
  explication par opération du relevé encore en suspens, et sans brouillard créé depuis lui.
- Arrêté, il est gardé tel quel et ses pointages sont figés (déclencheurs).
- Un compte mouvementé sans état arrêté jusqu'à la fin du mois se **justifie** à la fermeture ; il ne la bloque pas.
- Caisse : comparée au fonds laissé par les sessions validées. Une écriture qui la fait passer sous zéro prévient les comptables.

## Détail des taxes

- Chaque ligne de taxe garde son code, son taux et sa base, copiés de la pièce (`accounting_entrytax`). Ils entrent dans
  l'empreinte de l'écriture ; celle des écritures d'avant ne change pas.
- Les événements du Socle, du PMS et des Achats portent désormais le taux et la base. Une pièce ancienne reste lisible : sa base est
  alors le hors taxe de la famille, et le taux reste vide.
- Une ligne saisie à la main s'affiche « Sans détail ».

## Déclarations (`/declarations-taxe`)

- **Préparatoires** : rien n'est déposé, aucun formulaire officiel n'est imité, aucun taux n'est saisi.
- Mois entiers, à la suite ; une seule en préparation. Elle prend toute ligne de taxe validée qui n'est dans aucune déclaration
  arrêtée : une pièce oubliée passe dans la suivante, avec sa date.
- Taxe facturée (443), récupérable (445), autres (447, montrées à part). 4435 et 4455 attendent leur facture : affichées, non
  comptées.
- Contrôles : taxe comptée contre celle des pièces émises, base contre chiffre d'affaires. Un écart sur la taxe exige une
  explication.
- Arrêter (droit `tax_return.manage`, double authentification) fige les lignes et passe l'écriture de centralisation vers la taxe
  due ou le crédit à reporter, selon des règles publiées.

## Reporté ou à trancher

- Formats des relevés des banques et opérateurs, et des fichiers de virement : à compléter dès qu'on a des exemples.
- Comptes proposés à valider par le comptable : 631 (commissions), 4441 (taxe due), 4449 (crédit à reporter).
- Taxe exigible à l'encaissement plutôt qu'à la facture : non faite, la règle dépend du comptable. Périodicité, formulaires et
  dates limites de la RDC : non renseignés.
- Rapprochement en PDF : non fait. Prévision de trésorerie : C-L10.
