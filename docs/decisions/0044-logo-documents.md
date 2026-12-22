# 0044 — Logo de l'établissement sur les documents

## Choix

- **Un logo par établissement**, choisi sur sa fiche (`Establishment.logo`), et non par modèle de
  document : il se règle une fois et vaut pour tous. Permission `establishment.edit`.
- **Imprimé sur** les confirmations, factures et avoirs, reçus, relevés, relances, fiches
  d'enregistrement, bons cadeaux et rapports de caisse. Sans logo, rien ne change.
- **Image redessinée** : PNG ou JPEG de 2 Mo au plus, réenregistrée en PNG de 800 × 400 au plus, sans
  métadonnées ni marges vides. Le SVG est refusé : il peut contenir du code.
- **Facture émise immuable** : le logo est figé à l'émission (`legal_snapshot.logo_id`), comme les
  mentions légales ; un avoir reprend celui de sa facture. L'ancien fichier est donc conservé quand
  on remplace ou retire le logo.
- **Un logo illisible n'empêche jamais** de produire une pièce : elle sort sans lui, et l'erreur est
  écrite dans le journal technique.
- Route `establishments/<id>/logo` (`GET`, `POST`, `DELETE`), sans lien public ; chaque changement est
  journalisé (`establishment.logo`).
- `pillow`, déjà installé par ReportLab, devient une dépendance déclarée.

## Limites connues

| Sujet | Suite |
|---|---|
| Un document déjà produit (reçu, confirmation inchangée) garde son aspect | voulu |
| Un logo blanc ne se voit pas sur fond blanc | l'écran le signale |
| Logo dans les e-mails et sur la page de pré-enregistrement | à planifier si demandé |
