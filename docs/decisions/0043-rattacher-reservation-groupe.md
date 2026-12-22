# 0043 — PMS : rattacher une réservation existante à un groupe

## Choix

- **Rattacher** une réservation individuelle, en option ou confirmée, depuis la fiche du groupe.
  Son prix, ses dates, son occupant, sa source et son acompte ne changent pas. Seule la facturation
  devient celle du groupe.
- **Un acompte déjà versé reste au nom de celui qui l'a payé** : le Socle ne règle pas la facture
  d'un client avec l'argent d'un autre. L'écran le dit avant le rattachement.
- **Retirer du groupe** sans annuler : la réservation redevient individuelle, au même prix. Le
  groupe garde au moins une chambre en cours (`DERNIERE_CHAMBRE`).
- **Jusqu'à l'arrivée seulement** (`RESERVATION_FERMEE`) : ensuite, les folios sont ouverts au nom du
  payeur, et une charge se transfère d'un folio à l'autre.
- **Plafond de crédit** : contrôlé comme pour un ajout de chambres (0032) quand le responsable paie ;
  au retrait, pour la société qui paie de nouveau son séjour. Le dépassement exige `credit.override`
  et un motif.
- **Refus** : réservation déjà dans un autre groupe (`DEJA_EN_GROUPE`), autre devise
  (`DEVISE_DIFFERENTE`), groupe terminé ou complet.
- Permission `reservation.edit`. Journalisé sur la réservation (`reservation.group`) et sur le groupe
  (`group.attach`, `group.detach`).
- La confirmation du groupe déjà envoyée est signalée comme dépassée, comme pour tout changement.

## Limite connue

| Sujet | Suite |
|---|---|
| Rattacher un séjour déjà commencé | non prévu : transférer les charges |
