# 0053 — Point de vente : remises, offerts, menus, prix et tables (lot V-L7)

Spécifications du POS, sections 3.4, 3.5, 4.6 et 6.3.

## Remises et offerts

- **Deux remises** : sur une ligne ou sur une part à payer, en pourcentage ou en montant, toujours avec un motif.
  Une seule par ligne et une seule par part.
- **Le plafond est celui du rôle** (droit `bill.discount`, en %). Au-delà, un responsable donne son accord par
  code PIN, dans la limite de son propre plafond.
- **Plafond du Chef de salle : 0 %** dans le rôle modèle. Aucun taux n'est inventé : l'organisation le fixe sur
  son rôle. Le Directeur n'a pas de plafond.
- **Une remise de ligne et une remise de part se comptent ensemble** face au plafond, au prix de la carte.
- **La remise de part porte sur le total, taxes comprises**, répartie au prorata des lignes. Les taxes en
  pourcentage baissent d'autant ; une taxe d'un montant fixe ne bouge pas.
- **Offrir** (droit `bill.offer`) : l'article reste sur la commande, sort des disponibilités et figure au
  rapport, mais n'est ni dans l'addition, ni sur la facture, ni dans les ventes.
- **Une part n'est jamais modifiée** : la remise annule les parts ouvertes et les réécrit. Rien ne se remise
  après le paiement ; il reste le remboursement.
- **Tout offert** : la commande se termine sans paiement ni facture.

## Menus composés

- **Un menu est un article de la carte** (`is_menu`) avec des étapes ; chaque étape propose des articles, avec un
  supplément éventuel. Un article ne devient pas un menu après sa création.
- **Vendu, un menu devient une ligne par étape** : chacune va à son poste, avec ses taxes et sa famille.
- **Son prix se répartit au prorata des prix seuls** ; la somme est exacte.
- Avant l'envoi, un menu se retire entier ; ensuite, chaque plat s'annule comme les autres.
- Les horaires et les lieux de vente sont ceux du menu ; seuls comptent, pour un plat, « épuisé » et la quantité
  restante.

## Prix par lieu et par période

- **La grille est dans l'article**, sans route à part : lieu, jours, heures, prix. Le prix le plus précis
  l'emporte ; deux périodes d'un même lieu ne se chevauchent pas.
- **Le prix est celui de l'heure de saisie** et ne change plus.

## Tables, fusion et serveur

- **Changer de table** : vers une table libre du même lieu. **Fusionner** : lignes, menus, envois et couverts
  rejoignent l'autre commande ; celle-ci devient `fusionnee` et y renvoie. Refusé si une part est réglée.
- **Déplacer des lignes** : lignes entières, menus entiers, jamais une ligne réglée.
- **Les convives sont renumérotés** à la suite de ceux de la commande qui reçoit.
- **La cuisine voit « Vient de : Table 1 »** jusqu'à ce qu'elle confirme l'avoir lu.
- **Changer de serveur** : le nouveau est prévenu ; chaque ligne garde le nom de qui l'a saisie.
- Un seul droit : `order.transfer`.

## Limites connues

| Sujet | Suite |
|---|---|
| Taxe due ou non sur un article offert | Comptable |
| Plafonds de remise de chaque rôle | À fixer par l'organisation |
| Avis de déplacement imprimé en cuisine | Avec l'impression (V-L3 bis) |
