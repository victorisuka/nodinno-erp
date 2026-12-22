# 0026 — PMS, lot P-L10 : vigilance, objets trouvés, pré-enregistrement

## Choix

- **Vigilance** (`pms_watchentry`, 6.9) : un client signalé l'est dans toute
  l'organisation. Il n'est jamais refusé d'office (RG-RES-08) : la réservation se crée, les
  responsables sont prévenus, et l'arrivée attend leur décision (`pms_watchdecision`),
  acceptée ou refusée, commentée et journalisée. Un nouveau signalement demande une nouvelle
  décision. Les accompagnants comptent aussi.
- **Motif protégé** : la réception voit seulement qu'une décision est attendue. Lire le
  motif demande `watchlist.view` et chaque lecture est journalisée ; le journal d'audit ne
  recopie pas le motif.
- **Objets trouvés** (`pms_lostitem`, 7.8) : gardé, puis restitué ou jeté, une seule fois. Le
  dernier séjour de la chambre est rapproché comme piste, et l'objet est rappelé sur sa fiche
  (7.5). De la pièce présentée, on garde la nature et les quatre derniers caractères. Le ménage
  signale depuis sa tâche, sans voir le client (RG-HSK-04).
- **Pré-enregistrement** (`pms_preregistration`, 6.10) : première page publique d'un module,
  sur le modèle des invitations (empreinte du jeton seule en base, politique RLS de lecture par
  jeton, CSRF, débit limité). Lien valable jusqu'à la fin du jour d'arrivée ; un nouveau
  annule le précédent ; tout lien mort répond de la même façon. La page montre l'hôtel, les
  dates et le type, jamais ce qui a été saisi.
- **Rien d'office** : la saisie est chiffrée ; la réception (`stay.check_in` et
  `customer.sensitive`) la compare à la pièce, puis valide ou refuse. Valider **ajoute** la
  pièce à la fiche (`customers.complete_identity`), sans changer le nom ni remplacer une
  donnée connue. La saisie est effacée dès qu'elle est traitée, ou 30 jours après l'arrivée
  prévue.
- Permissions `watchlist.view`, `watchlist.manage` (sensibles), `lost_item.view`,
  `lost_item.report`, `lost_item.manage`. Rôles modèles version 17 : Directeur (tout),
  Réception et Gouvernante (objets), Femme de chambre (signaler un objet).

## Correctif au passage

- **Fusion de clients** : le PMS ne s'était jamais inscrit au point d'accroche du Socle
  (`MERGE_HANDLERS`). Après une fusion, les encaissements suivaient la fiche conservée et les
  folios restaient à l'ancienne : l'acompte n'était plus compté au départ. Réservations,
  folios, occupants, groupes, attente, agence, plans réservés et signalements suivent
  désormais (`services/guests.py`). Les fusions faites avant ce lot ne sont pas reprises.
- Un client qui a une réservation, un séjour ou un folio ouvert ne s'anonymise plus.

## Exigences du PMS encore ouvertes

| Sujet | Référence |
|---|---|
| Confirmation de réservation (PDF et e-mail) | EF-PMS-29, faite : décision 0027 |
| Fiche d'enregistrement avec signature : modèle à valider avec un hôtelier local | 7.1, 16.8 |
| Consignes de santé à accès restreint ; le formulaire public demande de ne pas en saisir | EF-PMS-37, fait : décision 0029 |
| Relances des factures de société | 9.2, fait : décision 0028 |
| Consultation hors ligne en lecture seule | 16.3 |
| Envoi automatique du lien de pré-enregistrement | 6.10, fait : décision 0034 |
