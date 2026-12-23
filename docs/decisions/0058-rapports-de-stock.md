# 0058 — Stock : rapports

Cahier des charges, section 7.1 (EF-INV-11). Suite des décisions 0056 et 0057.

## Ce que montre l'écran

`/rapports-de-stock` (`stock_report.view` : Directeur, Magasinier, Comptable), pour une période et tous les dépôts
ou un seul : du stock de début au stock de fin, consommation et rotation, valeur par famille et par article,
articles qui ne bougent pas, pertes, écarts d'inventaire, ventes sans stock. Impression et export Excel ;
l'export laisse une trace dans le journal.

## Règles

- **Tout se lit dans les mouvements**, à leur journée d'exploitation. Aucun total n'est stocké à part.
- **Une date passée garde sa valeur d'alors.** Chaque mouvement note le coût moyen de l'article qui en résulte
  (`average_cost`) ; un achat d'aujourd'hui ne change donc pas le stock valorisé d'hier. La migration
  `inventory/0007` a rejoué les mouvements existants pour le remplir.
- **Consommation** = ventes + sorties − retours. Les pertes et les écarts sont comptés à part.
- **Rotation** = consommation ÷ moyenne du stock de début et du stock de fin, en valeur. Sans stock, pas de rotation.
- **Reste pour** = quantité restante au rythme moyen de la période, en jours.
- **Début + mouvements = fin.** L'écart d'arrondi, ou la valeur que prend à son premier achat un article trouvé
  sans coût, est montré à part (« Autres variations »).
- Un stock négatif ou sans coût ne vaut rien ; l'écran dit combien d'articles n'ont pas de coût.
- Un mouvement corrigé et son inverse s'annulent si les deux sont dans la période ; sinon la correction compte
  au jour où elle est faite.
- Une vente synchronisée en retard compte à sa vraie journée : le rapport d'un jour passé peut donc encore bouger.
- Le rapport fournit la liste des dépôts : le Comptable le lit sans avoir droit aux articles.

## Laissé aux prochains lots

Péremption, transfert entre établissements, code-barres.
