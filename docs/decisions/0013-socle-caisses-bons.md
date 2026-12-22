# 0013 — Socle partagé, lot L6 : caisses, espèces et bons cadeaux

## Caisses et sessions (section 7)

- **Caisse** : poste d'un établissement, avec une devise principale et des devises acceptées
  (parmi celles de l'établissement). Paramétrée sur l'écran Moyens de paiement, avec la
  permission `payment_method.manage` (pas de permission dédiée).
- **Session** : ouverte par un caissier avec un **fonds par devise** ; la base garantit une
  seule session en cours par caisse (RG-CAI-01) et une seule session ouverte par caissier
  dans un établissement (RG-CAI-02). Une caisse déjà tenue refuse l'ouverture en nommant le
  caissier. **Passation** : le fonds de départ peut reprendre le comptage de la session
  précédente.
- États : ouverte → en clôture (plus aucun mouvement) → fermée (comptage et écart) →
  validée (verrouillée par la base).
- **Mouvements** signés, en ajout seul (RG-CAI-05) : encaissement, monnaie rendue,
  remboursement, contrepassation, dépôt, retrait, dépense de petite caisse. Retrait et dépense
  exigent un motif, et un justificatif au-delà de `socle.cash_receipt_threshold` (50).
  La base refuse tout mouvement hors d'une session ouverte (RG-CAI-03).
- **Attendu** par devise = fonds + somme des mouvements (section 7.3). Cartes, virements et
  mobile money encaissés pendant la session figurent dans un résumé « hors tiroir ».
- **Comptage à l'aveugle** (`socle.blind_count`, activé) : l'attendu reste masqué tant que la
  session est ouverte ou en clôture. Un écart au-delà de `socle.cash_discrepancy_threshold`
  (5, en devise principale) exige un motif.
- **Validation** par un responsable (`cash.validate`) ; jamais par le caissier de la session
  (RG-CAI-09). Événement `cash_session.validated`.
- **Session oubliée** : ouverte plus de `socle.max_session_hours` (24 h), elle est signalée ;
  un responsable peut la mettre en clôture d'office, puis la compter.
- `cash.open_sessions(établissement)` servira au PMS pour refuser la clôture de journée
  (RG-CAI-07).

## Espèces (RG-PAI-03, RG-PAI-04, RG-DEV-04)

- Un encaissement en espèces exige la **session ouverte du caissier connecté**, dans une
  devise acceptée par sa caisse. Tout encaissement fait pendant une session y est rattaché
  (colonne figée).
- **Rendu de monnaie** : le caissier saisit le montant remis ; l'écran affiche la monnaie à
  rendre avant validation, éventuellement dans une autre devise de la caisse, au taux du jour
  et au pas de caisse de cette devise. Le tiroir reçoit le montant remis et rend la monnaie.
- Remboursement en espèces : par la session ouverte de celui qui l'exécute.
- Contrepassation d'un encaissement en espèces : seulement tant que sa session est ouverte
  (« avant clôture ») ; les mouvements sont inversés. Après, un remboursement.

## Bons cadeaux (section 6.6, RG-PAI-09)

- **Vente** = un encaissement (carte, espèces…) marqué `bon_cadeau`, jamais affecté à une
  facture et jamais compté comme crédit du client : c'est un passif. Code unique de 12
  caractères lisibles (`XXXX-XXXX-XXXX`), validité d'un an par défaut.
- **Usage** = moyen de paiement de type `bon_cadeau` dans la devise du bon, avec le code.
  Le solde se recalcule à partir des usages (jamais réécrit) ; la base verrouille le bon et
  refuse tout dépassement, même par deux caisses à la fois. Un bon expiré ou annulé est refusé ;
  on n'achète pas un bon avec un bon.
- Contrepasser un usage rend le solde ; contrepasser la vente annule le bon s'il n'a jamais
  servi. Un paiement par bon ne se rembourse pas en argent.

## Rôles modèles (version 7)

Réceptionniste : `cash.use`, `gift_card.manage` ; Serveur : `cash.use` ; Comptable :
`cash.validate` ; Directeur : les trois.

## Reste à faire

| Sujet | Où |
|---|---|
| Sort du solde des bons expirés (produit ou dette) | Comptable, profil pays |
| Détail des coupures au comptage | fait : 0039 |
| Rapport de caisse imprimé | fait : 0039 |
| PDF du bon cadeau | fait : 0042 |
| Clôture de journée du PMS bloquée par une session ouverte (RG-CAI-07) | PMS |
| Événements de caisse et de bons lus par la Comptabilité | L7 |
