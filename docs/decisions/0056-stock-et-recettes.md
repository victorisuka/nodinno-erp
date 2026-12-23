# 0056 — Stock et recettes (lot V-L10)

Cahier des charges, section 7.1 (EF-INV-01 à 05, 07, 08 et 12 ; RG-INV-01, 02 et 05) ; spécifications du POS,
EF-POS-06 ; décision 0046 (C2 : le stock seul en V-L10).

## Deux modules qui ne se mélangent pas

- **`inventory` ne connaît pas le restaurant.** Il tient articles, dépôts, mouvements et coûts. Un autre module
  lui dit ce qu'une source a consommé (`movements.settle`) et ce qui empêche d'archiver (`USES`).
- **Les recettes appartiennent au point de vente**, qui sait ce que contient un plat. Sans le module Stock actif,
  la vente fonctionne comme avant et rien ne sort.

## Articles et mouvements

- Un article appartient à **un établissement**. Il se compte dans une unité (kg, g, l, cl, ml, pièce) et peut
  s'acheter dans une autre (« Casier » de 12). L'unité ne change plus après un mouvement ou une recette.
- **Coût moyen pondéré** sur tout l'établissement, dans sa devise principale. Seule une entrée le change ; les
  frais de transport se répartissent selon la valeur des lignes. Le prix saisi est hors taxes récupérables :
  l'écran le dit, aucun taux n'est supposé.
- **Un mouvement écrit ne change plus** (déclencheur en base) : il se corrige par un mouvement inverse, au même
  coût. Si l'entrée fausse est déjà entamée, on saisit d'abord la bonne, puis on annule l'autre.
- Pas de stock négatif par défaut (`inventory.allow_negative`) : une sortie manuelle trop grande est refusée.
- Il y a toujours **un dépôt par défaut**, créé à l'activation. Une migration le crée là où « Stock » était déjà
  activé quand il n'était qu'annoncé.
- Alerte une seule fois, quand le seuil est franchi ou que l'article vient à manquer.

## Ce que fait une vente

- **Une vente n'attend jamais le stock et n'est jamais refusée par lui** (V9). Le lecteur `pos.stock` traite les
  événements après coup ; ce qui manquait est noté sur le mouvement (`shortage`) et signalé.
- **À la clôture de la commande** : plats vendus, offerts, compris dans un séjour et plats d'un menu, avec leurs
  options. Un retrait (« sans oignon ») enlève l'ingrédient du plat.
- **Annulation après préparation** : une perte. Avant préparation : rien.
- **Remboursement** : retour seulement si « remettre en stock » est coché.
- Chaque ligne n'est réglée que de son **écart** : événement rejoué ou commande rouverte ne sortent pas deux fois.
- Le poste de préparation se sert dans son dépôt s'il en a un, sinon dans celui par défaut.

## Coût matière

- Coût d'une portion au coût moyen du moment ; marge sur le prix de la carte, hors taxes. S'il manque un coût,
  l'écran affiche « Coût incomplet » et aucune marge.
- Une recette modifiée vaut pour les commandes dont la sortie n'est pas encore faite ; le passé ne bouge pas.

## Laissé aux prochains lots du Stock

Inventaire physique (EF-INV-06 ; `stock_count.validate` est réservé), péremption, rapports (EF-INV-11), transfert
entre établissements, code-barres, commandes aux fournisseurs (module Achats). Les ventes faites avant
l'écriture d'une recette ne sont pas rattrapées.
