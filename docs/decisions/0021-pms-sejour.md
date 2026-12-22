# 0021 — PMS, lot P-L5 : arrivée, séjour, changement de chambre, départ

## Choix

- **Séjour** (`pms_stay`) : un par réservation, ouvert à l'arrivée, fermé au départ ; il
  garde l'historique des chambres (`pms_stayroom`, fin exclue) et les occupants
  (`pms_occupant`, clients du Socle ; leur identité reste chiffrée au Socle, décision B6).
- **Historique protégé par la base** : la réservation porte `room_from`, date depuis
  laquelle sa chambre la retient. L'exclusion des réservations porte sur
  [`room_from` ou arrivée, départ) : après un changement, l'ancienne chambre se revend dès la
  nuit suivante. L'historique a sa propre exclusion (`stay_room_no_overlap`) : jamais deux
  séjours dans une chambre la même nuit, passé compris (RG-SEJ-02).
- **Arrivée** (7.1, RG-SEJ-01) : réservation confirmée (une option se confirme d'abord), le
  jour d'arrivée en date d'exploitation (un client arrivé à 2 h compte pour la veille),
  chambre libre du type sur tout le séjour, jamais une chambre où un client est encore
  installé (départ du jour non enregistré). Une chambre sale demande une confirmation.
  Pièce d'identité du client principal exigée par défaut (paramètre
  `pms.identity_required`), vérifiée par `customers.has_identity` sans lire les valeurs.
- **Changement de chambre** (7.3, RG-SEJ-04) : motif obligatoire, chambre libre sur les
  nuits restantes. Vers un autre type, la disponibilité du type est recomptée ; le prix des
  nuits restantes n'est recalculé que si le surclassement est **facturé**, sinon il est
  offert au prix d'origine. Changement le jour même de l'entrée dans la chambre : aucune
  nuit n'y a été passée, la ligne d'historique change de chambre. L'ancienne chambre passe
  à l'état sale.
- **Prolongation et départ anticipé** (7.4, RG-SEJ-06) : seules les nuits ajoutées sont
  calculées au tarif en vigueur ; les nuits retirées disparaissent. Une prolongation exige
  la même chambre libre, sinon il faut d'abord changer de chambre.
- **Départ** (7.5, RG-SEJ-05) : jour du calendrier de l'hôtel (un départ à 2 h a consommé
  la nuit écoulée) ; avant la date prévue, les nuits non consommées sont retirées (au moins
  une nuit facturée) ; après, il faut prolonger d'abord. La chambre passe à l'état sale.
- **Listes du jour** (7.6, `/aujourdhui`) : arrivées (avec option signalée), départs,
  présents, non présentés ; filtre par type, impression.
- **Planning** : un séjour montre une barre par chambre occupée.
- Événements `stay.opened`, `stay.room_changed`, `stay.closed` (producteur `pms`).
- Rôles modèles version 12 : Réception et Directeur reçoivent `stay.check_in` et
  `stay.check_out`.

## Limites connues (lots suivants)

| Sujet | Lot |
|---|---|
| Folio, solde, facture au départ, départ non soldé autorisé (RG-SEJ-03) | P-L6 |
| Suppléments d'arrivée anticipée et de départ tardif | P-L6 |
| Fiche d'enregistrement (PDF, signature) | P-L6 |
| Vigilance à l'arrivée | P-L10 |
| Réduction de séjour interdite par le plan (autorisation d'un responsable) | à préciser |
