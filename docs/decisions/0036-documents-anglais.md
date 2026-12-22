# 0036 — Documents en anglais pour les clients étrangers

## Choix

- **Langue** : celle de la fiche client (du responsable pour un groupe) ; à défaut, celle de
  l'établissement. Deux langues, français et anglais ; une valeur inconnue donne le français. La
  réception peut choisir une autre langue à l'envoi d'une confirmation ou sur un brouillon de
  facture. L'interface reste en français.
- **Confirmations (réservation et groupe) et leur message : entièrement en anglais.** Dates avec le
  mois écrit (« 5 Jan 2027 »), montants « 1,234.50 USD », « VAT (TVA) ». Le contenu figé porte
  `language: "en"` ; sans cette clé il est en français, et les documents déjà envoyés restent à jour.
- **Factures, avoirs et reçus : bilingues.** Le texte français reste entier, l'anglais s'y ajoute ;
  montants au format français, aucune mention légale traduite ou inventée. Une pièce comptable
  tenue en RDC reste ainsi lisible par l'administration.
- **Lignes de facture** : les libellés écrits par le logiciel (nuitées, arrivée anticipée, départ
  tardif, pénalités) sont suivis de leur traduction. Un libellé saisi à la main reste tel quel, et
  le folio reste en français.
- **Modèles de documents** : un modèle anglais par document, facultatif. Sans lui, le modèle
  français sert, sinon les coordonnées bancaires manqueraient. `template_language` retient lequel a
  servi ; vide sur les pièces antérieures.
- **Noms anglais** : `translations.en` sur le type de chambre et sur le plan tarifaire (formule
  entière, services compris). À défaut, les formules courantes sont traduites (« Nuitée seule » :
  « Room only ») ; sinon le nom français reste.
- Aucune permission nouvelle.

## Limites connues

| Sujet | Suite |
|---|---|
| Pré-enregistrement (message et page publique) et relances en français seulement | à planifier |
| Demandes du client, noms de services et motifs d'avoir dans la langue de saisie | voulu |
| Autres langues (swahili, lingala, portugais…) | à planifier si besoin |
