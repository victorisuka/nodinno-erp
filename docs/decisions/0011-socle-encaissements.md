# 0011 — Socle partagé, lot L4 : encaissements, affectations, acomptes et compte client

## Moyens de paiement

- Paramétrés **par établissement**, chacun dans **une devise** (pour encaisser des dollars et
  des francs par mobile money, deux moyens), avec un compte comptable et des règles :
  commentaire obligatoire, plafond par encaissement, validation après vérification.
- Types : carte, virement, chèque, mobile money, espèces. Le code, le type et la devise ne
  changent plus après création (ils sont copiés sur les encaissements) ; un moyen se désactive.
- Permission `payment_method.manage` (ajoutée au catalogue, absente de la liste 13.1 des
  spécifications) : Directeur et Comptable dans les rôles modèles.

## Encaissement

- Numéroté `ENC-<établissement>-<exercice>-000001` (série non fiscale), lié à un client et à
  un moyen. Il garde son montant d'origine, sa devise et le taux vers la devise principale de
  l'établissement à l'instant de l'encaissement (RG-DEV-03). Sans taux : refus
  `TAUX_CHANGE_ABSENT` (RG-PAI-11).
- **Saisi** (chèque, virement : à vérifier, sans effet sur les factures), puis **validé** ;
  **partiellement affecté** ou **affecté** selon ce qui a été imputé. Contrepassé et remboursé
  arriveront avec le lot L5.
- **Jamais supprimé ni modifié** (RG-PAI-01) : déclencheur PostgreSQL sur la suppression et
  sur les colonnes de montant, de client, de moyen, de référence et de clé.
- **Clé d'idempotence obligatoire** (en-tête `Idempotency-Key`, unique par organisation) : un
  second envoi avec la même clé renvoie le même encaissement (200 au lieu de 201) ; la même clé
  pour un autre montant, client ou moyen est refusée (`CLE_IDEMPOTENCE_REUTILISEE`). Testé
  avec 8 envois simultanés : un seul encaissement. L'écran tire une clé par saisie.
- **Données de carte** : seuls les 4 derniers chiffres et la référence du terminal. Toute suite
  de 13 à 19 chiffres dans la référence, le commentaire ou les détails est refusée
  (`DONNEE_CARTE_INTERDITE`) avant tout enregistrement (RG-PAI-05).
- **Espèces refusées jusqu'au lot L6** (`CAISSE_FERMEE`) : la règle RG-PAI-03 exige une
  session de caisse ouverte et les caisses n'existent pas encore. `payments.cash_session_open`
  sera branché sur les sessions de caisse.

## Affectation (décision S6)

- Une affectation impute une part d'un encaissement validé sur une facture émise. Elle choisit
  les factures une à une, ou les plus anciennes d'abord. Elle ne se modifie ni ne se supprime.
- **Limites garanties deux fois** (RG-PAI-02) : par le service, lignes verrouillées, et par un
  déclencheur qui refuse toute affectation au-delà du montant encaissé ou du total de la
  facture.
- **Devises différentes** : l'affectation garde le montant pris dans la devise de
  l'encaissement, le montant porté sur la facture et le taux appliqué (celui de l'encaissement).
  Quand l'encaissement couvre le reste dû, la facture est soldée exactement, sans reliquat
  d'arrondi. L'écart de change sera calculé pour la Comptabilité.
- La facture passe à **partiellement réglée** puis **soldée** ; un trop-perçu reste un crédit.
- Une facture se règle par l'encaissement de son client, ou de la société à laquelle ce
  client est rattaché (une société qui paie les notes de ses employés).
- Facture et encaissement doivent être du **même établissement** ; le règlement d'un groupe
  entre établissements n'est pas couvert.

## Acompte et compte client

- Un acompte est un encaissement sans affectation, avec la référence qui l'a motivé
  (réservation, devis). Sur la fiche facture, les crédits du client sont proposés ;
  l'utilisateur confirme l'affectation (section 6.3).
- **Compte client** (E51), par devise et dans l'établissement : crédits disponibles,
  factures dues, solde net ; **relevé** : factures au débit, encaissements validés au crédit,
  solde cumulé. Permission `customer.view`.
- Un client qui doit de l'argent, ou à qui on en doit, ne s'anonymise pas.

## Reçu

PDF produit au premier affichage, après validation, puis conservé chiffré et renvoyé tel quel :
émetteur, client, moyen, montant, contre-valeur, factures réglées et crédit restant. L'heure
est celle du fuseau de l'établissement.

## Rôles modèles (version 5)

Réceptionniste, Serveur et Directeur : `payment.create` ; Comptable : `payment.view` et
`payment_method.manage` ; Directeur : `payment_method.manage`.

## Reste à faire

| Sujet | Lot |
|---|---|
| Contrepassation, remboursement, chèque impayé (RG-PAI-06, RG-PAI-08) | L5 |
| Sessions de caisse, espèces, rendu de monnaie (RG-PAI-03, RG-PAI-04) | L6 |
| Rapprochement des virements, chèques et mobile money | L7 |
| Événements `paiement.valide` lus par la Comptabilité, écart de change | L7, Comptabilité |
| Imputation chambre (RG-PAI-07) | PMS |
| Relevé de compte en PDF | à planifier |
