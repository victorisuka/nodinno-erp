# 0054 — Point de vente : à emporter, service en chambre, réservations de tables (lot V-L8)

Spécifications du POS, sections 4.2 et 4.7 (EF-POS-15 et EF-POS-17).

## Heures

- **Jours et heures sont ceux du lieu.** L'appareil envoie « 19:30 » et un jour ; le serveur les lit à l'horloge
  de l'établissement. Une tablette mal réglée ne décale rien.
- Une commande n'a qu'une heure : la prochaine fois qu'il sera cette heure. Une heure passée depuis moins
  d'une heure reste celle du jour (saisie après coup).

## À emporter

- **Nom et heure de retrait obligatoires**, téléphone facultatif. Le téléphone ne se montre qu'à qui a accès à
  la commande.
- **La famille de vente « à emporter » de l'article** (C5) fixe les taxes, si elle est renseignée ; sinon c'est
  la famille habituelle. Aucun taux n'est inventé.
- **Jamais mêlée à une autre commande** : fusion et déplacement de lignes refusés, les taxes diffèrent.
- « Encaisser avant d'envoyer » ne concerne toujours que le comptoir.

## En chambre

- **Possible dans un point de vente relié à un hôtel** (décision 0052), ou de type « Service en chambre ».
  La chambre est vérifiée quand l'hôtel est relié.
- **Supplément de plateau** : un article simple, choisi sur le point de vente, s'ajoute seul à l'ouverture.
  Indisponible, il est laissé de côté : il ne bloque pas la commande. Il se retire comme une autre ligne.
- Le numéro de chambre est repris au moment de mettre sur la chambre ; la personne se vérifie toujours.

## Liste commune (E95)

- Triée par heure. L'état se déduit des envois : à envoyer, en préparation, prête, remise.
- **Une commande payée y reste jusqu'à sa remise** ; une commande remise et non payée aussi, jusqu'au paiement.

## Réservations de tables (E96)

- **Une table déjà réservée ou trop petite est un avertissement**, pas une interdiction : seul le droit
  `table_reservation.override` permet de passer outre ; la réservation le montre.
- `table_reservation.manage` : Directeur, Chef de salle, Réceptionniste. `override` : Directeur, Chef de salle.
- **La table peut se choisir à l'arrivée.** Durée prévue de deux heures, modifiable.
- **Sur le plan**, la table s'annonce 30 minutes avant (réglable par point de vente) et reste annoncée en cas de
  retard jusqu'à la fin prévue. Ce n'est pas un blocage : d'autres clients peuvent s'y installer.
- **Installer ouvre la commande.** Un serveur la prend pour lui ; l'accueil, qui ne sert pas, choisit le
  serveur, prévenu aussitôt. Si cette commande est annulée vide, les clients sont de nouveau attendus.
- **« Non venue »** se dit à la main, une fois l'heure passée.
- **Rappel par e-mail**, 3 heures avant (`pos.reservation_reminder_hours`, 0 : aucun) : un seul par heure
  annoncée, aucun pour une réservation prise plus tard que ce délai.
- Une réservation à venir empêche de retirer sa table du plan, d'archiver le point de vente et d'anonymiser le
  client. Fusionner deux fiches déplace leurs réservations.
- Le journal garde l'heure, les couverts et la table, ni nom ni téléphone.

## Limites connues

| Sujet | Suite |
|---|---|
| Taxe propre à la vente à emporter | Comptable |
| Rappel par SMS ou WhatsApp | Aucun fournisseur choisi |
| Réservation en ligne par le client | Hors de ce lot |
| Livraison en ville | Hors des spécifications |
