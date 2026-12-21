# 0012 — Socle partagé, lot L5 : avoirs, contrepassations et remboursements

## Avoirs (section 5.6, workflow 9.2)

- Un avoir est une pièce `kind=avoir` émise d'un seul geste depuis la facture : lignes et
  quantités à créditer, **motif obligatoire**. Série fiscale propre `AV-<établissement>-<exercice>`
  (sans trou), référence de la facture d'origine, mêmes mentions (copie figée de la facture).
- **Montants repris de la facture d'origine**, au prorata des quantités, avec ses taux de taxe
  (jamais le taux du jour). La dernière part d'une ligne reprend exactement le reste : trois
  avoirs d'un tiers redonnent le total au centime près.
- **Plafond** (RG-FAC-03) : le total des avoirs ne dépasse pas le total de la facture, contrôlé
  par le service et par la base (déclencheur à l'émission de l'avoir). Un avoir peut créditer
  une facture déjà payée.
- **Effet** : le dû de la facture baisse ; crédité en totalité, elle passe à **annulée** (et son
  origine peut être refacturée). Le motif fait partie des colonnes figées.
- **Facture déjà payée** : l'excédent payé au-delà du nouveau dû revient aux encaissements,
  affectations les plus récentes d'abord, par des **lignes d'affectation négatives** liées à
  l'affectation libérée (rien n'est modifié ni supprimé). Il redevient un crédit du client ;
  l'utilisateur choisit ensuite de le garder, de l'affecter ailleurs ou de le rembourser.
- Pas de clé d'idempotence sur l'avoir : la facture est verrouillée pendant l'émission et le
  plafond empêche tout excès ; l'écran bloque le double clic.

## Contrepassation (section 6.5, RG-PAI-08)

- Écriture inverse avec motif obligatoire ; l'original reste visible, état **contrepassé**.
  Les affectations sont libérées et les factures réglées redeviennent dues.
- Le **jour même** (date d'exploitation de l'établissement) ; à tout moment pour un **chèque
  revenu impayé**. Après, la correction passe par un avoir ou un remboursement.
- Refusée sur un encaissement déjà remboursé. Clé d'idempotence obligatoire.

## Remboursement (section 6.5, workflow 9.4, RG-PAI-06)

- Par le **moyen d'origine**, sur la **part libre** de l'encaissement seulement : l'argent
  affecté à une facture ne se rembourse qu'après un avoir qui le libère (« un crédit ne se
  transforme jamais en argent sans remboursement tracé »). Contrôlé aussi par la base.
- **Seuil d'approbation** par établissement (`socle.refund_approval_threshold`, 100 par
  défaut, en devise principale) : au-delà, une demande part à un responsable ; **qui demande
  n'approuve jamais** (décision A4). L'accord exécute le remboursement, avec la clé et la
  référence gardées dans la demande. Page « Remboursements à approuver ».
- État **remboursé** dès qu'une part a été rendue et que rien ne reste libre ; sinon
  partiellement affecté. Espèces : refusé tant que les caisses n'existent pas (lot L6).

## Permissions et rôles (version 6)

`credit_note.create`, `payment.reverse`, `payment.refund` (sensibles, portée établissement) :
Directeur et Comptable.

## Relevé

Factures et opérations (contrepassation, remboursement) au débit ; avoirs et encaissements
au crédit.

## Reste à faire

| Sujet | Lot |
|---|---|
| Remboursement et rendu en espèces, mouvement de caisse | L6 |
| Choix d'un autre moyen que celui d'origine pour rembourser | à confirmer |
| Événements `avoir.emis`, `paiement.contrepasse`, `paiement.rembourse` lus par la Comptabilité | L7 |
| Facture partagée entre payeurs (section 5.5, RG-FAC-11, E47) : absente du plan des lots, non réalisée | à planifier |
