# 0032 — PMS : ajouter des chambres à un groupe existant (6.8)

## Choix

- **Toutes ou aucune**, comme à la création. Chaque chambre ajoutée est une réservation ordinaire au
  nom du responsable, à nommer ensuite dans la liste des occupants. Les dates peuvent différer de
  celles du groupe ; le prix est celui du jour de l'ajout.
- **Repris du groupe** : source, agence ou société, référence externe et facturation. Ils ne se
  ressaisissent pas.
- **Option** : si tout le groupe est encore en option, les nouvelles chambres le sont aussi, avec
  son échéance la plus proche. Sinon elles sont confirmées.
- **Plafond de crédit** : contrôlé sur les chambres ajoutées et sur celles du groupe qui ne sont pas
  encore arrivées, car l'encours ignore les réservations à venir (0025). Des ajouts successifs ne
  contournent donc pas le plafond. Le dépassement exige `credit.override` et un motif.
- **Refus** : groupe sans chambre en cours (`GROUPE_TERMINE`), plus de 100 chambres en cours
  (`GROUPE_INVALIDE`).
- Permission `reservation.create`, comme pour créer un groupe ; ajout journalisé
  (`group.add_rooms`). Clé d'idempotence obligatoire : un double envoi n'ajoute rien de plus.

## Limite connue

| Sujet | Suite |
|---|---|
| Rattacher au groupe une réservation individuelle déjà faite | à planifier si besoin |
