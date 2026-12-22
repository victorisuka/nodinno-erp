# 0042 — Bon cadeau en PDF

## Choix

- **Une page A5 en largeur**, à imprimer ou à envoyer : nom de l'hôtel, montant, code, date de
  validité, coordonnées. Couleur du modèle publié ; si elle est claire, les textes passent en sombre.
- **Pour qui, de la part de qui, message** : facultatifs, imprimés sans être conservés. Ce sont
  souvent les noms de personnes qui ne sont pas clientes. Ils passent dans le corps de la requête,
  jamais dans l'adresse.
- **Montant imprimé = ce que le bon vaut encore.** Un bon épuisé, expiré ou annulé ne s'imprime pas
  (`BON_INVALIDE`).
- **Langue** : celle de l'acheteur, sauf choix contraire (0036).
- Modèle de document `bon_cadeau`, facultatif : couleur, conditions et pied de page. Sans lui, seule
  la couleur du modèle de facture est reprise. Le logiciel n'ajoute **aucune condition légale** :
  il rappelle seulement ce qu'il applique, un usage en une ou plusieurs fois et la date de validité.
- Permission `gift_card.manage`. Chaque impression est tracée (`gift_card.print`), sans les noms.

## Limites connues

| Sujet | Suite |
|---|---|
| Envoi du bon par e-mail | à planifier si demandé |
| Logo ou image de l'hôtel | avec les modèles de documents, si demandé |
| Code à scanner | à planifier si demandé |
