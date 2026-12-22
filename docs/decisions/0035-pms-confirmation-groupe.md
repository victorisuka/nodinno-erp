# 0035 — PMS : une seule confirmation pour tout le groupe (6.2, 6.8)

## Choix

- **Un document, un message**, au responsable du groupe ou à une autre adresse. Même table
  (`pms_confirmation`, avec `reservation` ou `group`, jamais les deux), même suivi d'envoi et même
  modèle de document que la confirmation d'une réservation (0027).
- **Contenu** : chambres confirmées ou déjà arrivées, les identiques sur une seule ligne (type,
  formule, personnes, dates, prix) ; taxes, total du groupe, acomptes reçus et à verser par
  échéance ; conditions d'annulation, écrites une fois si elles sont les mêmes, sinon par sorte de
  chambre. Options, chambres annulées ou reparties n'y figurent pas.
- **Aucun occupant nommé** : la liste change jusqu'à l'arrivée. Nommer un occupant ne rend donc pas
  le document périmé, et l'anonymisation d'un occupant n'a rien à y effacer. Celle du responsable
  efface le document.
- **Prix masqués par défaut** quand chaque occupant paie sa chambre ; la réception peut les montrer.
- **Refus** : aucune chambre confirmée et attendue (`CONFIRMATION_IMPOSSIBLE`) ; chambres dans
  plusieurs devises (`DEVISES_DIFFERENTES`).
- La confirmation par chambre reste possible, pour un occupant. Aucune permission nouvelle.

## Limites connues

| Sujet | Suite |
|---|---|
| Document en français seulement | à planifier avec les documents en anglais |
| Liste des occupants à joindre à la confirmation | à planifier si besoin |
