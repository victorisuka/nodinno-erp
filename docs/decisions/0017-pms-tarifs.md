# 0017 — PMS, lot P-L2 : tarifs, saisons, restrictions et calcul du prix

## Choix

- **Plans tarifaires** (EF-PMS-10, 13) : code non modifiable, services inclus (texte pour
  l'instant ; ils déclencheront charges ou bons au POS), public (tous, une catégorie de
  client, une société et ses employés), remise du plan, annulation sans frais jusqu'à N
  heures avant l'arrivée puis pénalité en nuits ou en pourcentage, acompte (montant ou
  pourcentage, échéance en jours avant l'arrivée). Plan « Nuitée seule » (RO) créé à
  l'activation. Un plan s'archive.
- **Saisons** : plages de dates (fin incluse) ; la base refuse qu'une nuit soit dans deux
  saisons d'un même établissement.
- **Grille** (RG-TAR-01) : un prix par plan, type, saison (ou base) et jour (ou tous), avec
  sa validité. Un nouveau prix commence à une date (jamais passée) et **clôt** le prix en
  vigueur, sans l'écraser ; la base refuse deux prix de même clé qui se chevauchent.
  `tariffs.RATE_IMPACT` listera au lot P-L3 les réservations confirmées concernées
  (RG-TAR-02) — elles gardent leur prix (décision P6).
- **Le plus spécifique l'emporte** (interprétation de 4.2) : saison et jour précis, puis
  saison, puis jour précis, puis base.
- **Suppléments** par nuit : adulte au-delà des occupants inclus du type
  (`base_occupancy`, 2 par défaut), enfant selon des tranches d'âge à l'arrivée (gratuit,
  demi-tarif…, prix plein au-delà), lit supplémentaire ; propre à un type ou général. Un
  supplément non paramétré vaut zéro.
- **Restrictions** (EF-PMS-14) : séjour minimal, arrivée interdite, départ interdit, par
  période, plan et type. Le calcul les **signale** ; la réservation (P-L3) les refusera sauf
  dérogation tracée d'un responsable (RG-TAR-05).
- **Calcul unique** (`pricing.quote`, RG-TAR-07) : par nuit, tarif, suppléments, remise du
  plan, puis taxes du Socle (`taxes.calculate`, famille « hébergement », date de la nuit,
  exonérations du client). Une nuit sans tarif refuse tout en citant les dates (RG-TAR-04).
  Capacité du type et public du plan vérifiés. Devise : principale de l'établissement.
- **Sources de réservation** : liste de l'organisation, créée à l'activation (comptoir,
  téléphone, e-mail, agence, société, plateforme), paramétrable.
- **Heures usuelles** : `pms.check_in_time` 14:00 et `pms.check_out_time` 12:00 (à confirmer).
- Permission `rate.manage` (pms.tarif.gerer, sensible) : Directeur, rôles modèles version 10.
  Lecture des tarifs et calcul : `reservation.view`.

## Limites connues

- La taxe de séjour « par personne et par nuit » se calcule aujourd'hui par nuit (quantité
  1) : le Socle multiplie un montant fixe par la quantité de la ligne. À revoir avec le
  profil pays quand la taxe sera paramétrée.
- Un établissement où le PMS était actif avant ce lot n'a ni le plan RO ni les sources :
  les créer à l'écran Tarifs (ou rejouer l'initialisation).

## Reste à faire

| Sujet | Lot |
|---|---|
| Réservations touchées par un changement de grille (RG-TAR-02) | P-L3 |
| Refus et dérogation sur restriction | P-L3 |
| Services inclus déclenchant des charges | P-L6, POS |
| Politique d'annulation type, heures d'arrivée et de départ | hôtel pilote |
