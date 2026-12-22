# 0037 — Pré-enregistrement et relances en anglais

Suite de [0036](0036-documents-anglais.md) : même langue par défaut (client, sinon établissement).

## Choix

- **Pré-enregistrement** : message et page du client en anglais. Le lien porte la langue
  (`?lang=en`), sans rien enregistrer de plus ; un lien copié à la main la garde, et un lien périmé
  s'explique dans la bonne langue. Le client change de langue sur la page, sans perdre sa saisie.
- La page envoie sa langue au serveur (`Accept-Language`) pour le type de chambre et les erreurs de
  saisie.
- **Relances** : lettre et message entièrement en anglais. Une lettre n'est pas une pièce
  comptable, elle n'est donc pas bilingue ; les factures jointes restent telles qu'émises. Changer
  de langue remplace le message proposé, jamais un message retouché.
- La réception ou la comptabilité peut choisir une autre langue à l'envoi. Modèle anglais de
  relance facultatif ; à défaut, le modèle français.
- **`i18n/en.json`** ne couvre que les pages ouvertes au client. L'interface du personnel reste en
  français.
- Aucune table modifiée, aucune permission nouvelle.

## Limites connues

| Sujet | Suite |
|---|---|
| Ce que le client écrit (souhaits) arrive dans sa langue à la réception | voulu |
| Format des champs de date : celui du navigateur du client | sans suite |
| Liens et lettres envoyés avant ce lot : en français | sans suite |
