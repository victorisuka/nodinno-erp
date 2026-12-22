# 0034 — PMS : envoi automatique du lien de pré-enregistrement (6.10)

## Choix

- **Désactivé par défaut** : réglage `pms.pre_registration_days` (0 à 30 jours avant l'arrivée,
  0 = jamais), par organisation ou par établissement. L'hôtel décide d'écrire à ses clients.
- **Qui reçoit** : client d'une réservation confirmée, avec un e-mail, dont l'arrivée est à partir
  de demain et dans le délai réglé. Une réservation prise dans le délai reçoit le lien au
  passage suivant.
- **Qui ne reçoit pas** : option, arrivée du jour, société, client dont une pièce d'identité est
  déjà connue, client signalé tant que le responsable n'a pas accepté, et toute réservation qui a
  déjà eu un lien (la réception a pris la main). Un client qui a plusieurs chambres le même jour
  n'en reçoit qu'un.
- **Quand** : tâche `send_pre_registrations`, toutes les cinq minutes ; mise à l'envoi entre 8 h et
  20 h, à l'heure de l'hôtel. L'arrivée se compare à la date d'exploitation et à l'horloge : une
  clôture oubliée ne fait pas écrire trop tard.
- **Suivi** : même mécanique que les confirmations (`core/services/outgoing.py`, 0027). Un jeton neuf
  est tiré à chaque essai, car seule l'empreinte est gardée. Client et date sont relus au moment de
  l'envoi ; un envoi devenu sans objet est clos. Après le dernier essai, l'état « échec » s'affiche et
  la réception est prévenue (`pre_registration.failed`).
- Aucune permission nouvelle. L'envoi à la main ne change pas et remplace tout envoi en cours.

## Limites connues

| Sujet | Suite |
|---|---|
| Arrivée repoussée après l'envoi : l'ancien lien garde sa date limite, aucun autre ne part seul | la réception renvoie le lien |
| Un nouvel essai après une panne peut partir la nuit | accepté |
| Message en français seulement | à planifier avec les documents en anglais |
| Sans `celery beat` (poste de développement sans Redis), rien ne part seul | lancer la tâche à la main |
