# 0067 — Demandes d'achat (lot A-L6)

Spécifications Achats, section 4 ; suite des décisions 0061, 0062, 0064 et 0066.

## Demander (`/demandes-achat`, `purchase_request.create`)

- Une demande vient d'un service, pour un dépôt et une date de besoin. Une urgence se justifie. Les lignes sont des
  articles du stock ou du texte libre.
- Le formulaire montre le stock du dépôt, le seuil et ce qui est déjà commandé, pour éviter une double commande. Un
  bouton ajoute les articles sous leur seuil, sans quantité : c'est au service de la dire.
- Une date plus proche que le délai du fournisseur préféré est signalée, jamais refusée.
- Le prix estimé est facultatif, dans la devise de l'établissement, et caché sans `supplier_price.view`.
- Un brouillon n'est vu que par son auteur. Cinq pièces jointes au plus, visibles de l'auteur, des personnes qui
  valident et de celles qui voient les prix.

## Répondre (`purchase_request.approve`)

- Un simple droit, sans circuit par montant : une demande n'engage pas d'argent. La commande, elle, passe toujours par
  son circuit (0061). Le droit vaut pour tout l'établissement, pas service par service.
- Jamais sa propre demande : la base le refuse aussi. S'il n'y a personne d'autre pour répondre, l'envoi est refusé.
- On valide, on réduit (0 retire la ligne), on refuse ou on renvoie avec un motif. La quantité demandée reste lisible à
  côté de la quantité accordée. Renvoyée, la demande redevient le brouillon de son auteur.

## Commander (`/demandes-a-commander`, `purchase_order.create` et `supplier_price.view`)

- On choisit des lignes validées, un fournisseur et une quantité, en une ou plusieurs fois. Un aperçu précède toujours la
  création.
- Une commande en brouillon par fournisseur et par dépôt. Le même article de plusieurs demandes tient sur une ligne,
  arrondie au conditionnement, au minimum et au multiple ; l'arrondi est annoncé.
- La commande garde le lien vers ses demandes. Supprimer le brouillon ou retirer la ligne rend la quantité à commander.

## Suivre

- « En commande » et « reçue » se calculent depuis les commandes et les réceptions : rien n'est recopié, donc une
  contrepassation se voit aussitôt. Seul l'état de la demande est écrit.
- Une livraison partielle sert d'abord le besoin le plus proche. Une commande soldée satisfait la demande.
- « Annuler le reste » n'arrête pas la commande en cours.
- L'auteur est prévenu de la réponse et de l'arrivée ; les acheteurs, d'une demande urgente validée.

## Demande obligatoire

`purchasing.request_required` (non au départ, par établissement) : une commande ne se soumet alors que pour des quantités
demandées et validées, arrondi compris. L'achat direct y échappe : il a son plafond et son accord (0065). Que le
paramètre soit actif ou non, une quantité au-delà de ce qui est validé est refusée sur une ligne née d'une demande.

## Écarté ou reporté

Demandes nées de la Maintenance ou des Événements : ces modules n'existent pas encore. Un achat direct ne sert pas une
demande. Validation par service et circuit par montant : à reprendre si un établissement le demande.
