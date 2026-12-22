# 0030 — Anonymisation : effacer aussi les copies de l'identité (RG-CLI-09)

## Choix

- **Ce qui est effacé** en plus de la fiche : confirmations de réservation et lettres de relance
  (lignes et fichiers PDF), e-mail et saisie du pré-enregistrement, consignes de santé, demandes
  du client. Les fiches fusionnées dans celle-ci sont effacées aussi ; leur renvoi reste
  (RG-CLI-06).
- **Ce qui reste** : factures, avoirs et reçus avec le nom figé à l'émission (RG-CLI-05, 09).
- `pms_confirmation.customer` garde la personne nommée par le document : la réservation peut
  changer de client ensuite. Vide sur les lignes d'avant, il se lit alors sur la réservation.
- **Fichiers** : `core/services/files.remove` efface la ligne, puis le contenu après validation de
  la transaction ; une anonymisation annulée ne perd rien.
- **Journal** : il ne s'efface pas. Les envois de confirmation n'y inscrivent donc plus l'adresse
  du client ; elle reste sur la ligne d'envoi, qui s'efface.
- Un module branche son effacement sur `customers.ANONYMISATION_HANDLERS`.

## Limites connues

| Sujet | Suite |
|---|---|
| Le journal garde les valeurs déjà inscrites : fusions, modifications de fiche, adresses des confirmations envoyées avant ce correctif | durée de conservation du journal à fixer |
| Textes libres de l'équipe : notes de réservation et de groupe, motifs de vigilance, objets restitués | ne pas y écrire d'identité |
| Un e-mail déjà reçu et les sauvegardes de la base ne sont pas atteints | rotation des sauvegardes |
