# 0064 — Réceptions (lot A-L4)

Spécifications Achats, section 7 ; suite des décisions 0062 et 0063.

## Déroulement

- Une réception concerne une seule commande ; une commande peut arriver en plusieurs fois.
- « En contrôle », elle garde la saisie, même incomplète, sans toucher au stock. À la validation, le numéro, les
  entrées de stock et l'avancement de la commande s'écrivent ensemble, ou pas du tout. Une erreur, un dépôt en
  inventaire ou un taux de change manquant laissent la réception en contrôle.
- Validée, elle est figée par un déclencheur de la base. Une erreur se **contrepasse** : le stock ressort au même
  coût et dans les mêmes lots, la commande soldée se rouvre, le prix quitte l'historique. Le stock doit être là,
  sauf si l'établissement autorise le négatif. L'entrée ne se corrige pas depuis l'écran des mouvements.
- La même demande envoyée deux fois donne une seule fiche et une seule entrée.
- Une ligne laissée vide reste attendue, comme ce qui est refusé. Un article suivi peut arriver en plusieurs lots.

## Quantités

- Les comparaisons se font en unité de stock. Une ligne commandée au carton peut se compter au kilo ou à la pièce.
- Les deux tolérances (article ordinaire, article pesé à la livraison) sont des réglages, **à zéro au départ** :
  aucune valeur n'est supposée. Elles se comptent toutes livraisons confondues.
- Au-delà, la validation est refusée. Le magasinier refuse le surplus ou prévient un responsable ; celui-ci
  (`goods_receipt.exceed`) l'accepte avec une raison, gardée sur la réception et au journal. **Écart avec la
  spécification**, qui demandait une nouvelle version de commande : choix du porteur du projet tant que les
  tolérances ne sont pas fixées.
- À l'aveugle (réglage), les quantités commandées sont cachées dans la réception, même dans le refus. Le droit de voir
  les commandes les montre toujours : ne pas le donner à cette personne.

## Coût d'entrée

- Prix net de remise par unité de stock, plus la taxe si elle n'est pas récupérable, plus une part des frais, au
  taux de change du jour de réception.
- Les frais se partagent selon la valeur des lignes de stock. Chaque livraison prend sa part ; la dernière prend le
  reste, et le total retombe juste. Un reste soldé sans livraison laisse sa part de frais hors du stock.

## Commande

- Tout reçu : elle se solde seule, sauf si une nouvelle version ou un autre contrôle est en cours.
- Une commande approuvée, jamais envoyée, devient « envoyée » par le moyen « livrée sans envoi ».
- Avec une réception, elle ne s'annule plus : on solde le reste. Une nouvelle version ne descend pas sous le déjà
  reçu, contrôle refait à l'accord final.
- « Déjà commandé » ne compte plus que ce qui reste attendu. La hausse de prix se mesure sur la dernière réception,
  à défaut sur la dernière commande approuvée. Le prix proposé reste celui de la dernière commande, hors remise.

## Droits

`goods_receipt.view`, `.create` (Magasinier, Directeur), `.reverse` et `.exceed` (Directeur). L'Acheteur et le
Comptable consultent. Commander et recevoir est un cumul signalé ; un réglage peut interdire à l'acheteur de recevoir
sa propre commande. Le bon de réception ne porte aucun prix. La photo du bon de livraison est redessinée et chiffrée.

## Reste à faire

Refus d'une contrepassation après facture (A-L7) ; période comptable close ; tolérance par famille d'articles.
