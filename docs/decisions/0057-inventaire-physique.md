# 0057 — Stock : inventaire physique

Cahier des charges, section 7.1 (EF-INV-06, RG-INV-04). Suite de la décision 0056.

## Déroulement

1. **Ouvrir** un inventaire pour un dépôt (`stock_movement.create`). La feuille reprend les articles déjà passés
   par ce dépôt ; un article trouvé par surprise s'y ajoute.
2. **Compter à l'aveugle** : la feuille, à l'écran ou imprimée, ne montre pas la quantité attendue. Chaque article
   s'enregistre seul, donc plusieurs personnes comptent ensemble. On peut saisir « 2 casiers et 5 pièces ».
3. **Terminer** : les écarts et leur valeur apparaissent, les titulaires de `stock_count.validate` sont prévenus.
4. **Décider** (`stock_count.validate`, donné au Directeur) : valider, faire recompter, ou annuler avec un motif.

La quantité théorique reste visible sur « Articles en stock » pour qui y a accès : l'aveugle est une aide à
l'honnêteté du comptage, pas un secret.

## Règles

- **Le dépôt est verrouillé** jusqu'à la clôture : aucune saisie n'y entre ni n'en sort, sinon l'écart serait
  faux. Les autres dépôts continuent.
- **Une vente n'est jamais refusée.** Celles qui se servent dans ce dépôt attendent (`inventory_pendingsettlement`)
  et sortent du stock à la clôture. Conséquence : un article vendu *avant* d'être compté est retiré deux fois ;
  l'écran demande de compter hors service.
- **Non compté n'est pas zéro** : un article sans saisie garde sa quantité, l'écran le rappelle. Zéro le vide.
- Chaque écart devient un mouvement `inventaire`, au coût moyen du moment ; il ne change pas ce coût.
- Un inventaire clos ne change plus (déclencheur en base) ; une erreur se corrige par un nouvel inventaire.
- Le même compte peut compter et valider s'il a les deux droits : un petit établissement n'a parfois qu'une personne.

## Laissé aux prochains lots

Péremption, rapports (EF-INV-11 ; livrés, décision 0058), transfert entre établissements, code-barres.
