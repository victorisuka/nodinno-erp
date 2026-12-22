# 0041 — Envoi du relevé de compte par e-mail

## Choix

- **Depuis la fiche client**, sous le relevé affiché : l'envoi reprend la période et la langue
  choisies. L'adresse principale du client est proposée ; un message peut être ajouté.
- **Une personne l'envoie**, rien ne part seul, comme pour les relances (0028).
- **Permission `reminder.send`** (Directeur, Comptable) : écrire à un client au sujet de ce qu'il
  doit est le même droit que le relancer. Consulter le relevé reste dans `customer.view`.
- **Le document envoyé est conservé** (`socle_statementsending`), au contraire du relevé à l'écran :
  on peut rouvrir ce que le client a reçu.
- L'e-mail donne le solde par devise, à régler ou en faveur du client, à la date de fin.
- **Pas de double envoi par erreur** : même période, même adresse, même jour demande une
  confirmation (`DEJA_ENVOYE`).
- Suivi commun des e-mails (`core/services/outgoing.py`) : six reprises sur près d'une journée, puis
  échec visible. Pas de bouton « rejouer » : le relevé ne serait plus à jour, on en refait un.
- Un relevé vide n'est pas envoyé (`RELEVE_VIDE`).
- Fusion de clients : les envois suivent la fiche conservée. Anonymisation : ils sont effacés ; le
  journal garde la date et la période, sans l'adresse.

## Limites connues

| Sujet | Suite |
|---|---|
| Envoi groupé à toutes les sociétés, ou chaque fin de mois | à planifier si demandé |
| Factures jointes au relevé | non : la relance les joint déjà |
| Savoir si le client a ouvert l'e-mail | non prévu |
