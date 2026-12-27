# 0092 — Blanchisserie : lots de lavage, prestataire et pertes (lot BL-L2)

Spécifications Maintenance, Blanchisserie et Événements, sections 6.3, 12.3 et 16.3.

## Le lot

- À envoyer → au lavage → reçu → clos. Un lot s'annule seulement avant son départ ; ensuite, il se reçoit.
- Un lot part d'un lieu de linge sale vers un lieu de lavage. Une date de retour à venir est obligatoire pour l'envoyer.
- **Le linge parti reste compté dans le lieu de lavage et appartient au lot.** Un déplacement, une sortie ou un inventaire ne
  peut pas l'y reprendre (`LINGE_EN_LOT`) ; du linge hors lot, dans le même lieu, reste libre. Un mouvement de lot ne s'annule pas à part.
- Un lot en retard se signale une fois (tâche horaire) et reste visible au tableau.

## Le retour

- Propre + à relaver + abîmé + manquant = envoyé, par type (RG-LIN-03), tenu par le service **et** par la base.
- L'écran calcule le manquant. L'excédent se note et se met de côté : il n'entre pas au total (16.3).
- Le propre est rangé et le linge à relaver revient au sale dès la réception, sans attendre la réponse sur les manquants.
- L'abîmé va en réparation ; par défaut sa sortie est aussi demandée, avec l'accord habituel (RG-LIN-04).
- Un manquant reste « en lavage, à réclamer ». Il revient, ou sort en perte avec un motif et un accord ; une perte refusée se
  réclame de nouveau.
- Clore demande que tout soit réglé. Un lot clos est figé (déclencheur) ; seule sa facture peut encore s'y ajouter.

## Interne ou prestataire, à la pièce ou au kilo

Le point était ouvert (17.6). Les deux sont possibles, et rien n'est supposé :

- un **lieu de lavage** est la buanderie de l'hôtel, ou un prestataire avec son contact et, s'il est connu, son prix convenu hors taxe ;
- prix au kilo : le lot se pèse avant de partir ; à la pièce : le nombre envoyé compte ;
- le lot copie le prestataire et le prix au départ. Sans prix convenu, le coût attendu est inconnu, pas nul.

Le prestataire n'a pas de compte : il reçoit un bon en PDF, qui reprend ensuite les quantités rendues et ce qui manque.

## La facture

- Elle naît et se paie dans les Achats. La blanchisserie lui rattache des lots **clos** et compare son montant hors taxe
  récupérable au coût attendu. Un écart se voit ; il ne bloque rien.
- Une facture couvre plusieurs lots ; un lot n'est que sur une facture. Seules les factures bonnes à payer du prestataire
  concerné apparaissent : la gouvernante ne voit pas les autres fournisseurs.
- Il faut donc relier le lieu de lavage à une fiche fournisseur.

## Pertes

- Taux affiché par prestataire ou buanderie : manquants non revenus sur envoyés, lots reçus depuis 90 jours.
- `laundry.loss_alert_percent` vaut 0, donc **aucune alerte** : les spécifications parlent d'un taux « élevé » sans le chiffrer.

## Droits

- `laundry_batch.manage` : Linger, Gouvernante, Directeur. `laundry_batch.bill` (ajoutée) : Gouvernante et Directeur.

## Limites

- Les produits de lavage, les doses et la durée de vie en nombre de lavages viennent avec BL-L4.
- Une perte approuvée puis annulée dans les mouvements remet le linge au lavage, hors du lot ; le taux du lot ne change pas.
- Le rapprochement n'apparaît pas dans l'écran des Achats.
- Les dates se saisissent à l'heure de l'appareil ; le bon imprimé porte l'heure de l'établissement.
