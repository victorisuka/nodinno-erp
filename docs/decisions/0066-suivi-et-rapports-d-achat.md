# 0066 — Suivi et rapports d'achat (lot A-L5)

Spécifications Achats, section 10 ; suite des décisions 0062, 0064 et 0065.

## Suivi (`/suivi-achats`, `purchase_order.view`)

- En retard, attendues aujourd'hui, en attente d'un accord, approuvées à envoyer. Aucun montant.
- Une commande est en retard le lendemain de sa date, au jour de l'établissement, tant que tout n'est pas reçu. La
  date promise remplace la date prévue. Sans aucune date, un retard ne peut pas se voir : ces commandes sont listées
  à part.
- L'acheteur est prévenu une fois par date attendue (tâche horaire `warn_late_orders`). S'il est parti, ce sont les
  personnes qui peuvent envoyer les commandes.
- **Relance** (`purchase_order.send`) : e-mail prérempli avec le bon de commande joint, ou autre moyen noté. Elle
  suit la commande comme un envoi. Si la commande arrive ou change de date avant le départ, l'e-mail ne part pas.

## Rapports (`/rapports-achats`, `purchase_report.view` : Directeur, Comptable)

- **Achats** par fournisseur, famille, service et article : valeur des réceptions, frais et taxes non récupérables
  compris. Une réception compte à son jour de livraison ; sa contrepassation, au jour où elle est faite. Un mois
  passé garde donc ses chiffres. Exception, comme au Stock : une livraison saisie plus tard compte à sa vraie date.
- **Reste à recevoir** : l'état du jour, quelle que soit la période, hors taxe, au taux copié à la soumission.
- **Écarts de réception** : refusé, en trop, manquant (commande soldée sans tout recevoir). Une réception
  contrepassée était une erreur de saisie, pas un écart.
- **Évolution des prix** : du dernier prix d'avant la période au dernier de la période, tous fournisseurs.
- **Ponctualité** : commandes entières à la première date promise ÷ commandes dont cette date est passée. Un report
  ne l'améliore pas. Si le fournisseur n'a rien confirmé, la date prévue de la première version sert ; sans elle, la
  commande ne compte pas. Les achats directs non plus.
- **Conformité** : accepté ÷ livré, pondéré par la valeur livrée, pour qu'un article tout refusé pèse son prix.
- **Approbations** : délais, refus, délégations. Le fractionnement signalé se recalcule avec le circuit actuel.
- Export Excel, tracé au journal. Pas de CSV, comme décidé en 0040. Un établissement à la fois : celui qui est ouvert.

## Historique des prix (`/historique-prix`, `purchase_report.view`)

Chaque prix reçu, net de remise et hors taxe, par unité de stock, au taux du jour de l'achat. Une réception
contrepassée en est retirée. La courbe donne une couleur aux trois fournisseurs les plus fréquents.

## Reste à faire

Reçu non facturé, écarts de facture et échéancier (A-L7) ; avoirs attendus et avoirs en retard (A-L8) ; comparaison
de plusieurs établissements dans un même rapport.
