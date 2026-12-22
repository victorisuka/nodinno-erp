# 0029 — PMS : consignes de santé des clients (EF-PMS-37, RG-HSK-04)

## Choix

- **Deux informations séparées.** Le détail (« allergie aux plumes ») est une donnée sensible.
  La consigne pratique (« literie sans plumes ») suffit au travail : l'accueil et le ménage la
  voient avec les autres demandes du client, sans la raison ; le ménage ne voit pas le nom.
- **Rattachée à la fiche du client** : elle le suit d'un séjour à l'autre et compte aussi pour
  les occupants nommés à l'arrivée.
- **Détail chiffré**, absent de toutes les listes. Il se demande note par note, par un POST, pour
  que chaque lecture écrive une ligne au journal et qu'aucun rechargement ne la rejoue. Le
  journal ne garde ni le détail ni la consigne.
- **Accord du client** exigé à la saisie. Refusée pour une société, un client de passage
  (RG-CLI-07) ou une fiche anonymisée.
- **Effacement réel** à la demande : pas d'archivage. Une note se corrige en l'effaçant et en
  la ressaisissant.
- **Permissions** `health_note.view` et `health_note.manage`, sensibles, données au Directeur et au
  Réceptionniste comme le prévoit la spécification (16.1) ; version 19 des rôles modèles.
- La confirmation envoyée au client n'en dit rien.
- **Anonymisation** : `customers.ANONYMISATION_HANDLERS` (Socle) permet à un module d'effacer ses
  propres données. Le PMS efface les consignes de santé et les demandes saisies librement dans
  les réservations. En cas de fusion, les consignes suivent la fiche conservée.

## Limites connues

| Sujet | Suite |
|---|---|
| Une consigne mal rédigée peut révéler la raison : l'écran le rappelle, rien ne le bloque | formation |
| Pas de durée de conservation automatique | à fixer avec un conseil local |
| L'anonymisation n'efface pas le nom et l'e-mail des confirmations de réservation déjà produites | fait : décision 0030 |
