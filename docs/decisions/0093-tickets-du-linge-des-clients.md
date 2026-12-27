# 0093 — Blanchisserie : tickets du linge des clients (lot BL-L3)

Spécifications Maintenance, Blanchisserie et Événements, sections 7, 12.3, 16.2 et 16.3 ; règles RG-BLA-01 à 06.

## Le ticket

- Déposé → confirmé → en traitement → prêt → remis ; en litige tant qu'une réclamation est passée par là ; annulé.
- État ajouté : **non réclamé** (RG-BLA-06). Après le délai de garde, un responsable confie le linge aux objets trouvés du PMS,
  s'il est actif.
- Prix, taxes, délais et supplément express sont copiés au dépôt. Un changement de tarif ne touche aucun ticket.
- L'heure promise suit le plus long délai du ticket. Après l'heure limite, il compte à partir du lendemain à la même heure.
  Aucun délai express n'est donné par les spécifications : il vaut 0 et l'heure se saisit.
- Le nombre annoncé par le client et le nombre compté peuvent différer : sa réponse est alors obligatoire (`COMPTE_DIFFERENT`).
- Un retour après le départ demande l'accord du client (RG-BLA-04).
- « Prêt » demande de retrouver toutes les pièces. Rendre demande un nom, aucune réclamation ouverte, et un ticket réglé.
- Ce linge n'entre jamais dans les quantités de l'hôtel (RG-BLA-05).

## Une seule facturation (RG-BLA-01)

- À la confirmation, on choisit : **sur la chambre** ou **paiement direct**. Jamais les deux ; ce choix est ensuite figé par la base.
- Sur la chambre : une charge par ligne sur le folio, par le même service que le restaurant, donc avec les mêmes contrôles
  (séjour actif, imputation permise, plafond). Origine `blanchisserie`. La réception ne peut pas l'annuler au folio
  (`CHARGE_DE_LA_BLANCHISSERIE`) : le ticket se corrige à la blanchisserie, et les deux restent d'accord.
- Paiement direct : une facture du Socle, encaissée au Socle. Le linge se rend payé, ou au compte d'une société, ou sur motif
  d'un responsable.
- Renvoyer le même dépôt après une coupure ne crée qu'un ticket ; confirmer deux fois ne débite qu'une fois.

## Corriger

- Avant la confirmation, le dépôt se modifie librement. Après, un responsable corrige avec un motif : les anciennes lignes
  restent visibles, les charges sont inversées puis portées de nouveau.
- Un ticket facturé ne se corrige plus : il s'annule par un avoir, ou une réclamation le réduit.
- Un ticket confirmé s'annule tant que le traitement n'a pas commencé.

## Réclamations (7.5)

- Perte ou dommage, sur une ligne et un nombre de pièces ; décision : résolu, réduction ou refusé, toujours expliquée.
- La réduction passe par le document qui a facturé : charge négative sur le folio, ou avoir du Socle. Elle ne dépasse ni le prix
  de la ligne, ni le plafond de l'établissement. **Qui déclare ne s'accorde pas la réduction.**
- Le plafond dépend de la loi locale : il vaut 0, donc aucun plafond, et rien n'est imprimé sur le ticket.

## Départ du client

- Un départ avec du linge non rendu prévient ceux qui le remettent, et la réservation montre le ticket. Il ne bloque pas le départ.
- On note alors s'il faut attendre, expédier ou garder.

## Droits et vie privée

- `laundry_ticket.view/create/hand_over` : Linger, Réceptionniste, Gouvernante, Directeur. `laundry_ticket.adjust` (ajoutée) :
  Gouvernante et Directeur.
- Le nom du client ne se montre qu'à qui remet le linge ; les étiquettes portent le numéro et la chambre, jamais le nom (16.5).

## Limites

- Un dédommagement au-delà du prix facturé n'est pas géré : il relève d'un geste commercial décidé par la direction.
- La famille de vente, donc les taxes et le compte, se choisit pour chaque article ; rien n'est supposé.
- Porter sur la chambre demande que la blanchisserie et l'hôtel soient le même établissement.
- Le choix chambre ou paiement direct ne change plus après la confirmation : il faut annuler et refaire le ticket.
- Les heures s'affichent à l'heure de l'appareil ; le ticket imprimé porte l'heure de l'établissement.
