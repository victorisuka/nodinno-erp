# 0045 — Envoi groupé des relevés de compte

## Choix

- **Écran « Relevés de compte »** (`/releves`, permission `reminder.send`) : les clients de
  l'établissement qui doivent quelque chose, à la date de fin choisie **et encore aujourd'hui**. Un
  client qui a payé depuis, ou dont un crédit couvre la dette, n'y figure pas.
- **Une personne envoie**, rien ne part seul en fin de mois (0028, 0041).
- **Période proposée** : depuis le 1er du mois, ou du mois précédent dans les dix premiers jours,
  jusqu'à aujourd'hui, pour que le relevé liste aussi les factures à régler.
- **Cochés d'office** : ceux qui ont une adresse et pas encore de relevé pour cette période. Un envoi
  en échec ne compte pas : le client est proposé de nouveau. Cocher un client déjà servi vaut
  confirmation.
- **Sans e-mail** : l'adresse se saisit sur place, pour cet envoi, et celle du dernier relevé est
  reproposée ; la fiche ne change pas.
- **Chacun son relevé** : même document, même suivi et même langue qu'un envoi individuel (0041). Un
  refus n'arrête pas les autres ; l'écran dit qui n'a rien reçu et pourquoi.
- L'API prend 50 clients au plus par appel, et l'écran envoie par paquets de 20.
- L'historique réunit les envois de l'établissement, avec un filtre sur les échecs.

## Limites connues

| Sujet | Suite |
|---|---|
| Envoi automatique chaque fin de mois | à décider, si demandé |
| Le message ajouté est le même pour tous, sans traduction | l'écran le dit |
| Un relevé réunissant plusieurs établissements | non prévu : le compte est par établissement |
