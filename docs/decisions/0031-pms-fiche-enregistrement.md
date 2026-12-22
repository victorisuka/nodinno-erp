# 0031 — PMS : fiche d'enregistrement à signer (7.1)

## Choix

- **Document** : une fiche A4 par réservation, bilingue français / anglais, à imprimer et à signer
  à l'arrivée. Séjour, client, pièce d'identité, voyage, personnes qui accompagnent, signature du
  client et visa de la réception.
- **Cases vides** : ce que le PMS ne connaît pas (lieu de naissance, profession, provenance,
  délivrance de la pièce…) se remplit à la main. Une ligne vide par personne attendue et pas
  encore nommée. Une pièce périmée n'est pas imprimée : la réception relève la nouvelle.
- **Quand** : réservation confirmée (préparer l'arrivée) ou client installé. Sans prix ni
  consigne de santé, car elle passe de main en main.
- **Jamais conservée** : produite à la demande, donc aucune copie de l'identité à effacer lors
  d'une anonymisation (0030).
- **Droits** : `stay.check_in` pour imprimer. Sans `customer.sensitive`, la fiche sort avec les
  cases d'identité vides. Chaque impression et chaque lecture d'identité sont journalisées, sans
  les valeurs ; d'où un POST.
- **Modèle** : nouveau type « fiche_enregistrement » par entité juridique (couleur, en-tête,
  conditions du séjour, pied de page). Sans conditions publiées, la fiche n'en mentionne aucune.
- **Aucune mention légale n'est écrite dans le code**, ni référence à un texte : la signature
  certifie seulement l'exactitude des renseignements.

## Limites connues

| Sujet | Suite |
|---|---|
| Rubriques d'usage hôtelier courant : conformité au formulaire exigé en RDC non vérifiée | à valider avec un hôtelier local ou l'autorité compétente (16.8) |
| Signature sur écran et dépôt de la fiche signée scannée (7.1) | à planifier, avec une durée de conservation |
| Rubriques écrites à la main non reportées dans la fiche client | à planifier selon le formulaire validé |
| Pays et nationalité imprimés avec leur code à deux lettres, comme à l'écran | à planifier |
