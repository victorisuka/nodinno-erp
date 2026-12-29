# Base de données

PostgreSQL 19, une seule base pour toutes les organisations (`nodinno_erp_db` par défaut).
Ce document décrit la structure actuelle, telle que définie par les modèles et migrations de
`backend/apps/*/`. En cas de doute, les modèles font foi.

## Comptes et droits

| Rôle | Usage |
|---|---|
| `nodinno_owner` | Propriétaire de la base ; exécute les migrations (`DJANGO_DB_ROLE=owner`) |
| `nodinno_app` | Application ; sans `BYPASSRLS`, donc soumis à la RLS. Pas d'`UPDATE`/`DELETE` sur `core_auditlog`, pas d'écriture sur `django_migrations` |

Création : `infra/postgres/init.sql` (base + rôles) ou `infra/postgres/roles.sql` (rôles sur
une base existante).

## Isolation entre organisations

Trois niveaux, tous obligatoires pour une table cliente :

1. **Modèle** : hériter de `TenantModel` (`apps/core/models.py`). Le gestionnaire `objects`
   filtre sur l'organisation du contexte et ne renvoie rien sans contexte ; `save()` refuse
   d'écrire hors de l'organisation du contexte. `unscoped` est réservé au code du CORE.
2. **RLS** : la migration d'isolation appelle `apps/core/sql.isolation(table)` : RLS activée
   et **forcée**, politique `tenant_all` sur `organisation_id = app.organisation_id`,
   déclencheur qui fige `organisation_id`.
3. **Clés étrangères composées** : entre tables clientes, `apps/core/sql.composite(...)` crée
   une clé `(organisation_id, colonne) → (organisation_id, id)`, ce qui exige une contrainte
   unique `(organisation, id)` sur la table cible (nommée `<table>_org_id`).

Le contexte est posé par des GUC de transaction : `app.organisation_id`, `app.user_id`,
`app.platform` (console : ouvre organisations, adhésions, identités, accès support et audit
plateforme, jamais les tables métier), `app.lookup_*` (lecture d'une identité par valeur
exacte avant connexion).

Tests : `test_isolation.py` (SQL sans contexte : aucune ligne), `test_cross_access.py`
(chaque route cliente répond 404 sur l'objet d'une autre organisation).

## Conventions de modèle

- Clé primaire UUID (`UUIDModel`) ; `created_at`, `updated_at`, `created_by`, `updated_by`
  remplis automatiquement depuis le contexte.
- Verrouillage optimiste par champ `version` sur les objets édités à l'écran.
- Montants en `Decimal`, jamais en flottant.
- Codes et statuts en `TextChoices` ; valeurs en français (`brouillon`, `emise`…).
- Données sensibles chiffrées (Fernet, `DJANGO_FIELD_ENCRYPTION_KEY`) ; recherche par
  empreinte HMAC quand il faut retrouver une valeur chiffrée.

## Tables du CORE (`apps/core`)

### Identité (hors `TenantModel`, RLS par personne)

| Table | Rôle |
|---|---|
| `core_user` | Identité commune à toutes les organisations : e-mail (unique, insensible à la casse), téléphone, statut, verrouillage (`failed_attempts`, `locked_until`), `must_change_password`, `is_platform_staff` |
| `core_usermfa` | Secret TOTP chiffré, codes de secours (empreintes) |
| `core_passwordresettoken` | Jetons de réinitialisation (empreinte seulement) |
| `core_usersession` | Sessions suivies : empreinte de clé, appareil, IP, dernière activité, révocation |

### Organisation et structure

| Table | Rôle | Relations |
|---|---|---|
| `core_organisation` | Client (tenant) : code, pays, fuseau, devise, limites, `permissions_version` | — |
| `core_membership` | Adhésion d'une personne à une organisation (identifiant local, statut, validité) | → user |
| `core_invitation` | Invitation à usage unique (72 h, empreinte du jeton) | → membership |
| `core_legalentity` | Entité juridique : raison sociale, identifiants, devise comptable, début d'exercice, fin des livres fermés (`books_closed_through`) | — |
| `core_establishment` | Établissement : code, type, statut, devise principale et acceptées, heure de bascule, parent, logo | → legalentity, → establishment, → storedfile |

### Modules, droits, paramètres

| Table | Rôle | Relations |
|---|---|---|
| `core_organisationmodule` | Souscription à un module (dates) | — |
| `core_establishmentmodule` | État d'un module dans un établissement | → establishment |
| `core_role` | Rôle (copié d'un modèle ou personnalisé, verrouillé pour Administrateur) | — |
| `core_rolepermission` | Code de permission d'un rôle, plafond éventuel (`limit_value`) | → role |
| `core_rolegroup` | Groupe de permissions d'un rôle | → role |
| `core_roleassignment` | Affectation d'un rôle à une adhésion, périmètre, validité | → membership, → role |
| `core_roleassignmentestablishment` | Établissements d'une affectation | → roleassignment, → establishment |
| `core_platformsetting` | Valeurs des paramètres au niveau plateforme (sans organisation, sans RLS) | — |
| `core_settingvalue` | Valeurs de paramètres d'organisation ou d'établissement, verrou | → establishment |
| `core_numbersequence` | Compteur par établissement, type de pièce et période (format, remplissage, dernier numéro) | → establishment |

Les modules, permissions et rôles modèles ne sont **pas** en base : ils vivent dans le code
(`apps/core/catalogue.py` et les `manifest.py`). Les tables ne stockent que des codes.

### Transverses

| Table | Rôle |
|---|---|
| `core_auditlog` | Journal en ajout seul : action, objet, avant/après, IP, `correlation_id`, `support_access_id` ; organisation facultative (audit plateforme) |
| `core_notification` | Notification d'une adhésion (code + paramètres, traduits à l'écran) |
| `core_outboxevent` | Table d'envoi des événements temps réel |
| `core_platformstaffpermission` | Droits du personnel Nodinno (catalogue séparé) |
| `core_supportaccess` | Accès support demandé, accordé ou refusé par le client, limité dans le temps |
| `core_storedfile` | Fichier chiffré : nom, type, taille, SHA-256, chemin |
| `core_domainevent` | Événement métier publié : type, version de schéma, producteur, date, contenu, corrélation ; immuable |
| `core_eventdelivery` | Livraison d'un événement à un lecteur : accusé, tentatives, prochaine tentative, dernière erreur |

## Tables du Socle partagé (`apps/socle`)

### Clients (lot L1)

| Table | Rôle | Relations |
|---|---|---|
| `socle_customercounter` | Compteur des numéros clients (`C000001`), un par organisation | — |
| `socle_customer` | Client : personne ou société, catégorie, crédit, délai de paiement, statut (actif, archivé, fusionné, anonymisé), texte de recherche, données sensibles (naissance, nationalité) | → customer (société, fusion), → establishment (client de passage) |
| `socle_customercontact` | Téléphone (E.164) / e-mail, contact principal | → customer |
| `socle_customeraddress` | Adresses | → customer |
| `socle_customeridentitydocument` | Pièce d'identité : numéro chiffré + empreinte HMAC | → customer |

### Devises et taxes (lot L2)

| Table | Rôle | Relations |
|---|---|---|
| `socle_currency` | Devise : décimales, règle d'arrondi, pas de caisse, `locked` (figée après la première facture) | — |
| `socle_exchangerate` | Taux de change daté à la seconde | — |
| `socle_salesfamily` | Famille de vente (hébergement, restauration…) | — |
| `socle_tax` | Taxe : pourcentage ou montant fixe, incluse ou ajoutée, ordre, cascade, familles, clôture | — |
| `socle_taxestablishment` | Établissements où une taxe s'applique | → tax, → establishment |
| `socle_taxrate` | Taux daté ; contrainte d'exclusion : aucune période qui se chevauche (`btree_gist`) | → tax |
| `socle_taxexemption` | Exonération d'un client (une taxe ou toutes), motif, dates | → customer, → tax |

### Factures (lot L3)

| Table | Rôle | Relations |
|---|---|---|
| `socle_invoice` | Facture ou avoir (`kind`, `original_invoice`, motif `reason`, reçu provisoire `receipt_reference`, part `billing_group` / `part_number`) : statut, numéro (`number`, `number_value`, `series_period`), devise et taux figé, points de fidélité consommés (`loyalty_ref`, `loyalty_points`), dates, origine, totaux, copies du client et des mentions légales, version et langue du modèle (`template_language`), certification, PDF ; `precomputed` : lignes calculées par un module (folio), jamais recalculées | → legalentity, → establishment, → customer, → invoice (avoir), → storedfile |
| `socle_billinggroup` | Note partagée entre payeurs : mode, devise, total d'origine, objet facturé | → establishment |
| `socle_invoiceline` | Ligne : libellé, quantité, prix, remise (dont la part de fidélité), famille, totaux ; ligne d'origine pour un avoir | → invoice, → invoiceline |
| `socle_invoicelinetax` | Taxe appliquée à une ligne (copie du code, nom, taux, montant) | → invoiceline |
| `socle_documenttemplate` | Modèle de document versionné par entité juridique, type et langue | → legalentity |
| `socle_approvalrequest` | Demande d'approbation (remise, remboursement) : demandeur, valeur, décision, détails d'exécution | → user |

### Encaissements (lot L4)

| Table | Rôle | Relations |
|---|---|---|
| `socle_paymentmethod` | Moyen de paiement d'un établissement : type, devise, compte comptable, validation, commentaire obligatoire, plafond, actif | → establishment |
| `socle_payment` | Encaissement : numéro, montant, pourboire en plus, devise, taux vers la devise principale, état, référence, détails (4 derniers chiffres…), origine d'un acompte, clé d'idempotence (unique par organisation), reçu | → establishment, → customer, → paymentmethod, → storedfile, → user (validation) |
| `socle_paymentallocation` | Affectation : montant pris sur l'encaissement, montant porté sur la facture, taux ; ligne négative = libération d'une affectation (avoir ou contrepassation) | → payment, → invoice, → paymentallocation, → invoice (avoir), → paymentoperation |
| `socle_paymentoperation` | Contrepassation ou remboursement : montant, motif, référence, approbation, clé d'idempotence | → payment, → approvalrequest |

### Caisses et bons cadeaux (lot L6)

| Table | Rôle | Relations |
|---|---|---|
| `socle_cashregister` | Caisse : code, devise principale, devises acceptées, active | → establishment |
| `socle_cashsession` | Session : caissier, état, ouverture, clôture, validation, motif d'écart, passation | → establishment, → cashregister, → cashsession (précédente), → user |
| `socle_cashcount` | Par devise : fonds, attendu, compté (et ses coupures), écart | → cashsession |
| `socle_cashmovement` | Mouvement signé du tiroir, motif, justificatif, encaissement lié, clé d'idempotence | → cashsession, → payment |
| `socle_giftcard` | Bon : code unique, montant, devise, validité, encaissement de vente, annulation | → establishment, → customer, → payment |
| `socle_giftcarduse` | Usage d'un bon par un encaissement | → giftcard, → payment |

`socle_payment.cash_session` rattache un encaissement à la session du caissier (figé).

### Rapprochement (lot L7)

| Table | Rôle | Relations |
|---|---|---|
| `socle_bankstatement` | Relevé importé : nom, moyen, devise | → establishment, → paymentmethod |
| `socle_statementline` | Ligne : date, montant, référence, libellé (figés), état, encaissement pointé, écart | → bankstatement, → payment |
| `socle_reminder` | Relance : niveau, lettre figée, document, destinataire, état et essais d'envoi | → establishment, → customer, → storedfile |
| `socle_reminderline` | Facture citée dans une relance et reste dû ce jour-là | → reminder, → invoice |
| `socle_reminderpause` | Suspension des relances d'une facture : motif, reprise (une seule active) | → invoice |
| `socle_statementsending` | Relevé de compte envoyé : période, langue, document reçu, destinataire, état et essais d'envoi | → establishment, → customer, → storedfile |

`statement_line_payment_once` : un encaissement n'est pointé qu'une fois. Fusion de clients :
les déclencheurs des factures et encaissements n'acceptent un changement de client que vers
la fiche dans laquelle l'ancien client a été fusionné.

Contraintes notables :
- `cash_session_one_per_register`, `cash_session_one_per_cashier` : index uniques partiels
  (RG-CAI-01 et 02). Déclencheurs : aucun mouvement hors d'une session ouverte, mouvements
  jamais modifiés, session et comptages validés verrouillés, bon cadeau figé, usage d'un bon
  plafonné par son solde (verrou sur la ligne du bon).
- `payment_idempotency` : une clé d'idempotence par organisation.
- Déclencheur `socle_payment_immutable` : un encaissement ne se supprime pas ; montant,
  devise, taux, client, moyen, référence, détails et clé ne changent plus.
- Déclencheur `socle_allocation_check` : une affectation ne se modifie ni ne se supprime ;
  elle exige un encaissement validé et une facture due, et refuse tout dépassement du montant
  encaissé (moins les remboursements) ou du dû (total moins les avoirs). Une libération ne
  dépasse jamais ce qui reste de l'affectation libérée.
- Déclencheur `socle_operation_check` : une opération ne se modifie ni ne se supprime ; un
  remboursement ne dépasse pas la part libre ; pas de contrepassation après remboursement.
- `socle_invoice_immutable` refuse aussi qu'un avoir porte le total des avoirs d'une facture
  au-delà de son total (RG-FAC-03).
- `invoice_number` : numéro unique par (organisation, établissement, type, période, valeur).
- `invoice_origin` : une même origine (`origin_type`, `origin_id`) n'est facturée qu'une fois
  hors factures annulées.
- Déclencheurs `socle_invoice_immutable` et `socle_invoice_line_immutable` : une facture
  émise ne peut être ni supprimée, ni remise en brouillon, ni modifiée sur ses colonnes figées ;
  ses lignes et taxes non plus.

## Tables du PMS (`apps/pms`)

| Table | Rôle | Relations |
|---|---|---|
| `pms_amenity` | Catalogue des équipements de l'organisation | — |
| `pms_roomtype` | Type vendu : code, nom, traductions, capacité, lits, équipements, ordre, statut | → establishment |
| `pms_room` | Chambre : numéro, type actuel, bâtiment, étage, équipements propres, propreté, statut | → establishment, → roomtype |
| `pms_roomtypeperiod` | Type d'une chambre sur une période (historique daté) | → room, → roomtype |
| `pms_connectingroom` | Paire de chambres communicantes (A avant B) | → room ×2 |
| `pms_roomblock` | Mise hors service : motif, début, fin (exclue, facultative), levée | → room |
| `pms_roomhold` | Qui retient une chambre hors service, et jusqu'à quand ; la chambre revient avec la dernière retenue | → roomblock |
| `pms_bookingsource` | Source de réservation (direct, agence, société, plateforme) | — |
| `pms_rateplan` | Plan tarifaire : public, remise, annulation, acompte, repas compris (`meals`), formule en anglais (`translations`), statut | → establishment, → socle_customer (société) |
| `pms_season` / `pms_seasonperiod` | Saison et ses plages (fin incluse) | → establishment, → season |
| `pms_rate` | Prix par nuit : plan, type, saison ou base, jour ou tous, validité | → rateplan, → roomtype, → season |
| `pms_supplement` | Supplément adulte, enfant (tranches d'âge) ou lit, général ou par type | → roomtype |
| `pms_stayrestriction` | Séjour minimal, arrivée ou départ interdit, sur une période | → rateplan, → roomtype |
| `pms_reservation` | Réservation : numéro, dates, personnes, statut, option, totaux, règles copiées, acompte demandé, pénalité, dérogation, prix négocié, nom attendu, code de campagne, clé d'idempotence, version | → establishment, → socle_customer (client, apporteur), → roomtype, → room, → rateplan, → bookingsource, → socle_invoice (pénalité) |
| `pms_stay` | Séjour : arrivée et départ réels, par qui, souhait de ménage (à nettoyer, ne pas déranger), additions du restaurant sur la chambre (permises, bloquées, au-delà du plafond) | → reservation (unique), → establishment |
| `pms_mealuse` | Repas compris déjà pris : jour, repas, rang de la personne ; un seul actif pour chacun | → stay |
| `pms_stayroom` | Chambre d'un séjour sur une période (fin exclue), motif du changement | → stay, → room |
| `pms_occupant` | Personne logée (client principal ou accompagnant) | → stay, → socle_customer |
| `pms_folio` | Folio d'un séjour : payeur, routage, état, facture du Socle | → stay, → socle_customer, → socle_invoice |
| `pms_charge` | Charge immuable : journée, sorte, origine, référence, montants et taxes copiés, charge inversée, motif | → stay, → folio, → charge |
| `pms_cleanlinessevent` | Trace d'un changement de propreté : avant, après, motif | → room |
| `pms_housekeepingtask` | Tâche de ménage d'une chambre un jour : motif, priorité, personne, état, heures | → establishment, → room, → core_membership |
| `pms_roomissue` | Panne signalée : description, bloquante, mise hors service, état, résolution | → room, → roomblock |
| `pms_reservationgroup` | Groupe : nom, responsable, règle de facturation, clé d'idempotence ; contingent : date de libération, demandeur | → establishment, → socle_customer |
| `pms_agency` / `pms_agencyrate` | Conditions d'une agence et taux particuliers par plan ou type | → socle_customer ; → agency, → rateplan, → roomtype |
| `pms_commission` | Commission ou ajustement : base, taux, montant, état, règlement | → agency, → reservation |
| `pms_waitlistentry` | Client en attente d'un type complet : dates, personnes, dernière alerte | → establishment, → socle_customer, → roomtype, → reservation |
| `pms_watchentry` / `pms_watchdecision` | Client signalé et motif ; décision d'un responsable sur une arrivée | → socle_customer ; → reservation |
| `pms_lostitem` | Objet trouvé : lieu, rangement, état, restitution | → establishment, → room, → reservation |
| `pms_preregistration` | Lien envoyé au client : empreinte du jeton, échéance, état et essais de l'envoi automatique, saisie chiffrée ; lisible sans organisation par le seul jeton (`token_select`) | → reservation |
| `pms_confirmation` | Confirmation : contenu figé, document, destinataire, état et essais d'envoi ; `customer` : personne nommée ; porte sur une réservation ou un groupe, jamais les deux | → reservation ou → reservationgroup, → socle_customer, → storedfile |
| `pms_healthnote` | Consigne de santé : détail chiffré, consigne pratique | → socle_customer |
| `pms_closure` | Journée clôturée : jour, rapport figé, avertissements, par qui | → establishment |
| `pms_reservationnight` | Prix copié d'une nuit : tarif, suppléments, remise, hors taxe, taxes, total | → reservation |

Contraintes d'exclusion (`btree_gist`) : une chambre n'a qu'un type par nuit
(`room_type_period_no_overlap`) et pas deux mises hors service qui se chevauchent
(`room_block_no_overlap`). Numéro de chambre et code de type uniques par établissement.
Aussi : aucune nuit dans deux saisons (`season_period_no_overlap`), aucun chevauchement de
deux prix de même plan, type, saison et jour (`rate_no_overlap`), un supplément par sorte
et par type (index uniques partiels). Une chambre n'est jamais attribuée à deux réservations
actives (option, confirmée, arrivée) sur une même nuit (`reservation_room_no_overlap`, à partir
de `room_from`, date depuis laquelle la réservation tient sa chambre) ; jamais deux séjours dans
une chambre la même nuit, historique compris (`stay_room_no_overlap`) ; une charge postée ne se modifie ni ne se supprime
(déclencheur `charge_immutable`), une nuitée par séjour et par nuit (`charge_night_once`) ; une
tâche de ménage par chambre et par jour (`housekeeping_task_once`) ; une clôture par
établissement et par jour (`closure_once`), jamais modifiée ni supprimée (déclencheur
`closure_frozen`) ; une commission par réservation (`commission_once`), figée une fois payée
(déclencheur `commission_frozen`) ;
numéro et clé d'idempotence uniques.

## Point de vente (`apps/pos`)

| Table | Rôle | Relations |
|---|---|---|
| `pos_outlet` / `pos_outletregister` | Point de vente, type, horaires des services, préavis de réservation, supplément de plateau ; caisses utilisées | → establishment, → menuitem ; → outlet, → socle_cashregister |
| `pos_station` | Poste de préparation ; dépôt du Stock où il se sert (sans clé étrangère) | → establishment |
| `pos_terminal` | Appareil déclaré : empreintes du code et de la clé, échéance, dernière connexion ; serveur identifié par PIN ; opérations annoncées en attente | → establishment, → outlet, → socle_cashregister |
| `pos_terminalpresence` | Personne déjà venue sur ce terminal, dernière fois | → terminal, → core_user |
| `pos_syncoperation` | Geste fait hors ligne, contenu figé : identifiant, rang, sorte, auteur, heure de saisie corrigée, état, refus, avis, décision | → establishment, → terminal, → core_user, → order, → bill, → socle_cashsession |
| `pos_category` | Famille de la carte : couleur, famille de vente, poste | → establishment, → station |
| `pos_menuitem` | Article : noms, prix, préparation, horaires, disponibilité et journée où elle vaut | → establishment, → category, → station, → core_storedfile |
| `pos_menuitemoutlet` | Lieu où l'article se vend ; aucune ligne : partout | → menuitem, → outlet |
| `pos_optiongroup` / `pos_option` | Groupe d'options (choix ou retrait, minimum, maximum) et ses choix | → establishment ; → optiongroup |
| `pos_menuitemoptiongroup` | Groupe proposé sur un article, dans l'ordre | → menuitem, → optiongroup |
| `pos_recipeline` | Ingrédient d'une portion d'un article ou d'une option : article de stock (sans clé étrangère), quantité, unité ; quantité vide : retrait | → menuitem ou → option |
| `pos_pricerule` | Prix d'un article pour un lieu, une période, ou les deux | → menuitem, → outlet |
| `pos_menustep` / `pos_menustepitem` | Étape d'un menu composé ; article proposé et supplément | → menuitem ; → menustep, → menuitem |
| `pos_area` / `pos_table` | Zone du plan ; table : numéro, places, forme, case sur la grille | → outlet ; → outlet, → area |
| `pos_order` | Commande : numéro du jour, mode, couverts, serveur, état, clé d'idempotence ; hors table : contact, chambre, heure prévue ; événement servi, cité sans clé étrangère | → establishment, → outlet, → table, → socle_cashsession, → core_user |
| `pos_orderline` / `pos_orderlineoption` | Ligne : nom, prix et taxes copiés, quantité, convive, étape, note, allergie ; choix copiés | → order, → menuitem ; → orderline, → option |
| `pos_ordermenu` | Menu vendu : nom, prix et quantité copiés ; ses plats sont des lignes | → order, → menuitem, → core_user |
| `pos_linediscount` | Remise ou offert d'une ligne : quantité, %, montant, motif, demandeur, accord, retrait | → orderline, → socle_cashsession, → core_user |
| `pos_tablereservation` | Réservation d'une table : début, fin, couverts, client ou nom, contact, état, table prise malgré l'avertissement | → establishment, → outlet, → table, → socle_customer, → order |
| `pos_tablereminder` | Rappel envoyé, un par heure annoncée | → tablereservation |
| `pos_orderoperation` | Saisie déjà reçue d'un appareil | → order |
| `pos_preparationticket` | Envoi à un poste : numéro dans la commande, état, heures, par qui, saisi hors ligne | → order, → station, → core_user |
| `pos_cancellation` | Annulation d'une ligne envoyée : quantité, motif, perte, demandeur, accord, vue par le poste | → orderline, → socle_cashsession, → core_user |
| `pos_pin` | Code PIN d'une personne : empreinte, date | → core_membership |
| `pos_pinattempt` | Échecs d'un code sur un terminal, fin du blocage | → pin, → terminal |
| `pos_bill` | Part à payer : convive, total, remise et son motif, remise de fidélité et ses points, état, réglée par une facture, sur une chambre ou au compte d'un événement, clé d'idempotence, motif, première impression | → establishment, → order, → socle_invoice, → socle_customer, → socle_cashsession, → core_user |
| `pos_billline` | Quantité d'une ligne dans une part : montants, remise, remise de fidélité et taxes figés | → bill, → orderline |
| `pos_billrefund` | Remboursement : motif, date d'exploitation, argent rendu, retour en stock | → bill, → socle_invoice (avoir), → socle_cashsession, → core_user |
| `pos_billsending` | Facture envoyée par e-mail et suivi de l'envoi | → bill, → socle_invoice |
| `pos_roomcharge` | Part mise sur une chambre : séjour, chambre et nom copiés, journée de l'hôtel, annulation (motif, date, caisse) | → bill, → core_establishment (hôtel), → socle_cashsession, → core_user |
| `pos_eventcharge` | Part portée au compte d'un événement, une seule fois : numéro et nom copiés, annulation (motif, date, caisse) ; **ne change que pour s'annuler** (`pos_event_charge_frozen`) ; événement cité sans clé étrangère | → bill, → socle_cashsession, → core_user |
| `pos_inclusion` | Quantité d'une ligne comprise dans un séjour (repas pris) ou dans le forfait d'un événement, retrait | → orderline, → core_establishment (hôtel), → socle_cashsession, → core_user |
| `pos_sessionreport` | Rapport de fin de service, copié à la validation de la caisse (une copie par caisse, figée) | → socle_cashsession |

Numéro de commande unique par lieu et par date d'exploitation (non fiscal, un trou est permis) ; clé
d'ouverture et identifiant de saisie uniques ; une commande sur place a une table et des couverts.
Une ligne a une seule remise active, et ne se paie ni ne s'offre deux fois (`line_discount_guard`,
`free_units_fit`). Une ligne envoyée et ses choix ne changent plus, sauf pour rejoindre une autre commande (déclencheurs `line_frozen`,
`line_option_frozen`) ; une annulation ne se modifie ni ne se supprime (`cancellation_frozen`).
Une part réglée et ses lignes ne changent plus (`bill_frozen`, `bill_line_guard`), sauf la facture qui la
remplace au nom d'un client ; un remboursement est figé (`bill_refund_frozen`), comme le
rapport d'une caisse validée (`session_report_frozen`). Une imputation ne change que pour être annulée, une
seule fois (`room_charge_frozen`) ; un repas compris, que pour être retiré (`inclusion_guard`). `stay_id` n'est
pas une clé étrangère : le point de vente fonctionne sans l'hébergement.
Noms uniques parmi les éléments actifs d'un établissement (index partiels) ; clé d'un terminal unique ;
prix et quantité restante jamais négatifs.

## Stock (`apps/inventory`)

| Table | Contenu | Liens |
|---|---|---|
| `inventory_warehouse` | Dépôt ; un seul par défaut par établissement | → establishment |
| `inventory_stockitem` | Article : code, unité, unité d'achat et son contenu, seuil d'alerte, coût moyen, suivi de la péremption | → establishment |
| `inventory_stocklevel` | Quantité d'un article dans un dépôt | → stockitem, → warehouse |
| `inventory_stockmovement` | Mouvement figé (déclencheur) : sorte, quantité signée, coût, coût moyen après, reste, manque, motif, source, inverse | → establishment, → stockitem, → warehouse, → stockmovement |
| `inventory_stockbatch` | Lot daté d'un article dans un dépôt : numéro, date, quantité, dernière alerte ; jamais plus que `inventory_stocklevel` | → stockitem, → warehouse |
| `inventory_stockmovementbatch` | Lots pris ou rangés par un mouvement ; figé (déclencheur) | → stockmovement, → stockbatch |
| `inventory_stockcount` | Inventaire physique d'un dépôt : numéro, état, qui et quand ; un seul en cours par dépôt, figé une fois clos | → establishment, → warehouse, → core_user |
| `inventory_stockcountline` | Article compté : attendu, trouvé, remarque, coût à la validation | → stockcount, → stockitem, → core_user |
| `inventory_pendingsettlement` | Vente qui attend la fin d'un inventaire, une par source | → establishment |

## Approbations (CORE)

| Table | Contenu | Liens |
|---|---|---|
| `core_approvalpolicy` | Circuit d'un type de pièce, pour l'organisation ou un établissement ; devise | → establishment |
| `core_approvalpolicystep` | Étape : montant maximal (vide : au-delà), position, rôle | → approvalpolicy, → role |
| `core_approval` | Demande sur une version de pièce ; une seule en attente par pièce ; montant et auteurs figés | → establishment |
| `core_approvalstep` | Étape copiée du circuit : sollicitée le, rappelée le | → approval, → role |
| `core_approvaldecision` | Réponse, au nom de qui ; ni modifiable ni supprimable (déclencheur) | → approval, → approvalstep |
| `core_approvaldelegation` | Pouvoir prêté pour une période | → membership (deux fois) |

## Achats (`apps/purchasing`)

| Table | Contenu | Liens |
|---|---|---|
| `purchasing_suppliercategory`, `purchasing_paymentterm` | Listes de l'organisation : catégories, conditions de paiement | — |
| `purchasing_supplier` | Fournisseur : code unique, identifiants fiscaux, conditions, état, blocage, fiche gardée après fusion | → suppliercategory, → paymentterm, → supplier |
| `purchasing_suppliercontact`, `purchasing_supplieraddress` | Contacts (un seul principal), adresses | → supplier |
| `purchasing_supplierestablishment` | Établissement qui utilise le fournisseur | → supplier, → establishment |
| `purchasing_supplierdocument` | Contrat, attestation : fichier chiffré, expiration, rappel | → supplier, → core_storedfile |
| `purchasing_supplierbankaccount` | Coordonnées bancaires chiffrées ; une proposition et une valeur en vigueur au plus, deux personnes différentes | → supplier, → core_user |
| `purchasing_supplieritem` | Article vendu : conditionnement, minimum, multiple ; un seul préféré par article | → supplier, → inventory_stockitem |
| `purchasing_supplierprice` | Prix daté par palier ; sans chevauchement (contrainte d'exclusion) | → supplieritem |
| `purchasing_purchasetax` | Taxe d'achat : taux, récupérable ou non ; aucune au départ | — |
| `purchasing_department` | Services de l'établissement, avec le dépôt proposé dans leurs demandes | → establishment, → inventory_warehouse |
| `purchasing_purchaserequest` | Demande d'achat : numéro à la première soumission, date de besoin, urgence, état, réponse ; deux personnes différentes (contrainte) | → establishment, → department, → inventory_warehouse, → core_user |
| `purchasing_purchaserequestline` | Quantité demandée, accordée et abandonnée ; prix estimé | → purchaserequest, → inventory_stockitem |
| `purchasing_purchaserequestlink` | Part d'une ligne servie par une ligne de commande (clé stable), en unité de stock | → purchaserequestline, → purchaseorder |
| `purchasing_purchaserequestfile` | Pièce jointe d'une demande | → purchaserequest, → core_storedfile |
| `purchasing_purchaseorder` | Commande, ou achat direct (`direct`) : numéro à la première soumission, état, contact, date promise, retard déjà signalé (`late_notified_for`) ; devise figée après soumission (déclencheur) | → establishment, → supplier, → core_user |
| `purchasing_purchaseorderversion` | Contenu daté : dépôt, conditions, totaux, taux de change copié, PDF ; une en vigueur et une en cours au plus ; figée hors brouillon (déclencheur) | → purchaseorder, → inventory_warehouse, → paymentterm, → core_storedfile |
| `purchasing_purchaseorderline`, `purchasing_purchaseorderfee` | Lignes (clé stable d'une version à l'autre, conversion et taxe copiées) et frais ; figés avec leur version (déclencheur) | → purchaseorderversion, → inventory_stockitem, → department, → purchasetax |
| `purchasing_purchaseordersending` | Envoi au fournisseur, relance ou avis d'annulation : moyen, adresse, essais | → purchaseorderversion, → core_user |
| `purchasing_purchasereceipt` | Réception : numéro à la validation, bon de livraison, photo, surplus accepté, taux copié ; clé d'envoi unique ; figée une fois validée (déclencheur) | → establishment, → purchaseorder, → purchaseorderversion, → core_storedfile, → core_user |
| `purchasing_purchasereceiptline` | Livré = accepté + refusé, motif, lot, date, température, coût d'entrée ; figée avec sa réception (déclencheur) | → purchasereceipt, → inventory_stockitem, → inventory_warehouse, → inventory_stockmovement |
| `purchasing_purchaseinvoice` | Facture d'un fournisseur : numéro unique hors factures rejetées, échéance, totaux du document, auteurs, avoir attendu, taux copié, règlement noté et son montant ; figée une fois bonne à payer (déclencheur) | → establishment, → supplier, → core_storedfile, → core_user |
| `purchasing_purchaseinvoiceline` | Ligne facturée, reliée à une ligne de commande (clé stable), à ses frais ou à rien ; résultat du rapprochement et écarts ; figée avec sa facture (déclencheur) | → purchaseinvoice, → purchaseorder, → purchasetax |
| `purchasing_purchasereturn` | Retour d'une réception : numéro à la validation, avoir ou remplacement, motif de contrepassation ; clé d'envoi unique ; figé une fois validé (déclencheur) | → establishment, → purchasereceipt, → core_user |
| `purchasing_purchasereturnline` | Ligne rendue : quantité, motif, dépôt, valeur au coût d'entrée ; figée avec son retour (déclencheur) | → purchasereturn, → purchasereceiptline, → inventory_warehouse, → inventory_stockmovement |
| `purchasing_purchasereturncredit` | Avoir attendu : part d'une ligne rendue déjà facturée, au prix payé ; jamais modifiée (déclencheur) | → purchasereturnline, → purchaseinvoiceline |
| `purchasing_purchasecreditnote` | Avoir d'un fournisseur sur une facture : numéro unique par fournisseur, raison, totaux, taux copié ; figé une fois contrôlé (déclencheur) | → establishment, → supplier, → purchaseinvoice, → purchasereturn, → core_storedfile, → core_user |

### Comptabilité

| Table | Rôle | Relations |
|---|---|---|
| `accounting_ledger` | Dossier : un par société, référentiel, état ; monnaie et société figées une fois actif (déclencheur) | → core_legalentity |
| `accounting_account` | Compte : numéro unique par dossier et figé, nature, collectif, lettrable, à rapprocher, devise et axes imposés, état | → ledger |
| `accounting_journal` | Journal : code, type et dossier figés, compte de trésorerie, validation automatique | → ledger, → account |
| `accounting_fiscalyear` | Exercice : dates sans chevauchement (contrainte d'exclusion), premier mois tenu | → ledger |
| `accounting_period` | Mois ou inventaire : état, fermeture et motifs, réouverture à deux personnes (contrainte) ; scellée une fois clôturée (déclencheur) | → fiscalyear, → core_user |
| `accounting_department` | Service de la société, exigé en classes 6 et 7 ; place dans le résultat de l'hôtel | → ledger |
| `accounting_thirdparty` | Tiers d'un compte collectif : code unique par compte ; fusionné, il désigne son successeur | → ledger, → account, → thirdparty |
| `accounting_entry` | Écriture : numéro continu par journal et exercice, état, origine, empreinte ; immuable une fois validée, jamais dans une période non ouverte (déclencheurs) | → ledger, → journal, → fiscalyear, → period, → entry (source), → core_user |
| `accounting_entryline` | Ligne : débit ou crédit, devise d'origine, pièce suivie ; équilibre au total et par établissement vérifié en fin de transaction (déclencheur différé) | → entry, → account, → thirdparty, → department, → core_establishment |
| `accounting_entryfile` | Justificatif, figé avec l'écriture | → entry, → core_storedfile |
| `accounting_matching` | Lettrage : numéro par compte, origine, date de règlement ; figé, sauf pour le défaire avec un motif (déclencheur) | → ledger, → account, → thirdparty, → entry (écart), → core_user |
| `accounting_matchingline` | Part d'une ligne, positive au débit ; total nul vérifié en fin de transaction (déclencheur différé) | → matching, → entryline |
| `accounting_postingrule` | Règle d'imputation : cas et conditions, uniques par dossier | → ledger, → core_establishment |
| `accounting_ruleversion` | Version : état, dates sans chevauchement (contrainte d'exclusion) ; figée une fois publiée (déclencheur) | → postingrule, → core_user |
| `accounting_ruleline` | Ligne : sens, compte fixe ou du moyen de paiement, service ; figée avec sa version | → ruleversion, → account, → department, → thirdparty |
| `accounting_sourcedocument` | Pièce reçue : une par événement, état, motif d'anomalie, versions de règles ; figée une fois comptabilisée, jamais supprimée (déclencheurs) | → ledger, → core_domainevent, → core_establishment, → entry, → dailygroup |
| `accounting_dailygroup` | Regroupement d'une journée : clients de passage, par point de vente ou moyen de paiement ; sorties de stock des ventes | → ledger, → core_establishment, → entry |
| `accounting_stockfamily` | Nature d'une famille d'articles, unique par nom et dossier | → ledger |
| `accounting_expenseinvoice` | Facture de frais : numéro unique par fournisseur, état, document ; figée une fois soumise (déclencheur) | → ledger, → core_establishment, → thirdparty, → core_storedfile, → entry, → core_user |
| `accounting_expenseline` | Ligne : compte, service, montant et taxe ; figée avec sa facture | → expenseinvoice, → account, → department |
| `accounting_paymentorder` | Ordre de règlement : moyen, état, empreinte du fichier, référence ; figé hors brouillon (déclencheur) | → ledger, → core_establishment, → journal, → entry, → core_user |
| `accounting_paymentline` | Pièce réglée, avance ou avoir déduit ; une pièce n'est que dans un ordre en cours (index unique partiel) | → paymentorder, → thirdparty |
| `accounting_statementtable` | Table de correspondance : numéro, état, postes en JSON ; un brouillon et une publiée au plus, deux personnes ; figée une fois publiée (déclencheur) | → ledger, → core_user |
| `accounting_bookseal` | Clôture informatique : dernier mois, contenu, états gardés, empreinte enchaînée ; une demande à la fois, deux personnes ; figée une fois prononcée (déclencheur) | → ledger, → period, → statementtable, → core_user |
| `accounting_sealedbook` | Livre conservé, un par sorte et par clôture ; figé (déclencheur) | → bookseal, → core_storedfile |
| `accounting_entrytax` | Taxe d'une ligne : code, taux, base et montant copiés de la pièce ; figée avec l'écriture (déclencheur) | → entryline |
| `accounting_bankaccount` | Coordonnées d'un compte : numéro chiffré, quatre derniers signes, modèle de colonnes ; une par journal | → ledger, → journal |
| `accounting_treasurystatement` | Relevé : période, soldes, empreinte du fichier unique par journal, état gardé en JSON ; figé une fois arrêté (déclencheur) | → ledger, → journal, → core_user |
| `accounting_treasuryline` | Ligne de relevé : date, montant signé, référence, explication ; rang 0 : solde de départ du premier relevé | → treasurystatement |
| `accounting_pointing` | Pointage : origine, écriture créée, encaissements à lettrer ; mêmes montants des deux côtés, vérifiés en fin de transaction (déclencheur différé) ; figé avec l'état | → ledger, → journal, → entry, → treasurystatement |
| `accounting_pointedstatementline` | Ligne de relevé pointée, une seule fois | → pointing, → treasuryline |
| `accounting_pointedentryline` | Ligne d'écriture pointée, une seule fois | → pointing, → entryline |
| `accounting_taxreturn` | Déclaration de taxe : période, montants en JSON, solde ; une seule en préparation, figée une fois arrêtée (déclencheur) | → ledger, → entry, → core_user |
| `accounting_taxreturnline` | Ligne retenue par une déclaration arrêtée, une seule fois ; figée (déclencheur) | → taxreturn, → entryline |
| `accounting_allocationkey` | Clé de répartition : base (pourcentage, surface, effectif, chambres occupées, chiffre d'affaires) | → ledger |
| `accounting_keyshare` | Part d'une clé : établissement, service (vide : le même), valeur | → key, → core_establishment, → department |
| `accounting_allocation` | Charge à répartir : service de départ, débuts de comptes, clé | → ledger, → core_establishment, → department, → key |
| `accounting_analyticentry` | Répartition ou reclassement d'un mois, avec les poids utilisés ; figé, seule l'annulation s'ajoute (déclencheur) | → ledger, → period, → allocation |
| `accounting_analyticline` | Montant signé par compte, établissement et service ; total nul par compte (déclencheur différé) ; figée | → analyticentry, → account, → core_establishment, → department, → entryline |
| `accounting_exporttemplate` | Modèle de colonnes pour un autre logiciel | → ledger |
| `accounting_accountingexport` | Trace d'un fichier remis : période, empreinte, dernier numéro de chaque journal ; figée (déclencheur) | → ledger, → core_establishment |
| `accounting_inventorywork` | Travail d'inventaire d'un exercice : fait, ou sans objet avec un motif ; figé avec l'exercice (déclencheur) | → fiscalyear |
| `accounting_yearnote` | Texte d'une note annexe ; figé avec l'exercice (déclencheur) | → fiscalyear |
| `accounting_openingline` | À-nouveau : solde par compte, ou pièce ouverte d'un tiers ; figé (déclencheur) | → fiscalyear, → account, → thirdparty, → core_establishment, → entryline |
| `accounting_assetfamily` | Famille d'immobilisations : comptes et durée proposés, unique par nom et dossier | → ledger, → account |
| `accounting_asset` | Immobilisation : code unique par dossier, valeur, dates, état, sortie | → ledger, → assetfamily, → account, → core_establishment, → department, → core_storedfile, → entry |
| `accounting_assetcost` | Coût d'un bien : achat ou frais, avec la ligne d'écriture qui l'a compté | → asset, → entryline |
| `accounting_assetcomponent` | Composant : valeur, valeur résiduelle, durée et comptes ; point de départ du plan | → asset, → account |
| `accounting_depreciation` | Dotation d'un composant pour un mois ; figée, inactive si son écriture est corrigée (déclencheur) | → assetcomponent, → period, → entry |
| `accounting_assetcount` | Inventaire physique d'un établissement, un seul en cours | → ledger, → core_establishment, → core_user |
| `accounting_assetsighting` | Bien vu, abîmé ou introuvable, une fois par inventaire | → assetcount, → asset |
| `accounting_budget` | Version de budget : établissement, exercice, état, auteurs ; une en préparation et une approuvée au plus ; figée une fois approuvée (déclencheur) | → ledger, → fiscalyear, → core_establishment, → core_user |
| `accounting_budgetline` | Montant d'un mois, par service et compte ou groupe ; figé avec sa version (déclencheur) | → budget, → department |
| `accounting_budgetalert` | Dépassement déjà signalé, un par ligne | → budgetline |
| `accounting_cashschedule` | Échéance répétée de la prévision de trésorerie | → ledger |
| `accounting_consolidation` | Consolidation de gestion : période et monnaie | → ledger |
| `accounting_consolidationmember` | Société réunie | → consolidation, → ledger |
| `accounting_groupparty` | Tiers qui désigne une autre société de l'organisation | → thirdparty, → ledger |
| `accounting_elimination` | Opération réciproque confirmée : montant, écart et motif | → consolidation, → ledger |

### Maintenance (`apps/maintenance`)

| Table | Rôle | Relations |
|---|---|---|
| `maintenance_location` | Lieu de l'arbre ; `source_module` et `source_ref` désignent la chambre ou l'étage du PMS | → core_establishment, → location |
| `maintenance_family` | Famille d'équipements et type de problème, unique par nom | → core_establishment |
| `maintenance_team`, `maintenance_teammember` | Équipe technique et ses membres | → core_establishment, → core_user |
| `maintenance_equipment` | Équipement : code unique, lieu ou équipement qui le contient, importance, garantie, valeur d'achat, état, compteur | → location, → family, → equipment, → core_storedfile |
| `maintenance_equipmentmove` | Déplacement d'un équipement | → equipment, → location |
| `maintenance_meterreading` | Relevé de compteur ; figé (déclencheur) | → equipment |
| `maintenance_workorder` | Ordre de travail : nature, priorité, exécutant, date, état, contrôle ; plan ou contrôle d'origine, un seul par passage (`due_key`) ; attente cumulée, coûts copiés à la clôture ; figé une fois clos (déclencheur) | → location, → equipment, → team, → core_user, → workorder |
| `maintenance_workordertask` | Point à vérifier ; figé avec l'ordre (déclencheur) | → workorder |
| `maintenance_worktime` | Temps d'une personne, un seul ouvert à la fois ; `offline` : heure du téléphone ; figé avec l'ordre (déclencheur) | → workorder, → core_user |
| `maintenance_gesture` | Geste reçu du téléphone d'un technicien : identifiant unique par personne, heure du geste et heure de réception | → workorder, → core_user |
| `maintenance_roomblock` | Blocage d'une chambre demandé par un ordre, un par ordre : période, état, réponse de l'hébergement | → workorder, → core_user |
| `maintenance_request` | Demande d'intervention : lieu, type, priorité, délai, état | → location, → equipment, → family, → workorder, → core_user |
| `maintenance_requestfollower` | Personne qui a signalé le même problème | → request, → core_user |
| `maintenance_photo` | Photo d'une demande ou d'un ordre (avant, après) ; figée avec l'ordre (déclencheur) | → request, → workorder, → core_storedfile |
| `maintenance_plan`, `maintenance_plantask` | Plan d'entretien : portée, rythme (calendrier, compteur), exécutant ; ses consignes | → equipment, → family, → location, → team, → contract, → core_user |
| `maintenance_plantarget` | Équipement ou lieu suivi par un plan : prochain passage, compteur de départ, nombre de passages | → plan, → equipment, → location |
| `maintenance_planskip` | Passage sauté, avec son motif | → plantarget, → core_user |
| `maintenance_contract`, `maintenance_contractequipment` | Contrat d'entretien : prestataire, dates, montant, délai, document ; équipements couverts | → core_storedfile, → equipment |
| `maintenance_inspection` | Contrôle obligatoire saisi par l'établissement : fréquence, organisme, échéance | → equipment, → location |
| `maintenance_inspectionreport` | Rapport de contrôle ; figé (déclencheur) | → inspection, → workorder, → core_storedfile |
| `maintenance_orderpart` | Pièce d'un ordre : article et dépôt du stock, ou saisie ; quantité, retour, coût de sortie ; clé unique de l'envoi ; figée avec l'ordre (déclencheur) | → workorder, → core_user |
| `maintenance_orderexpense` | Montant du prestataire, saisi ou part d'une facture des Achats ; figé avec l'ordre (déclencheur) | → workorder, → core_user |
| `maintenance_orderpurchase` | Demande d'achat née d'un ordre, et sa dernière livraison | → workorder, → core_user |
| `maintenance_blockedperiod` | Période vraiment bloquée d'une chambre, une seule ouverte par blocage : nuits perdues | → roomblock |
| `maintenance_deadlinewarning` | Alerte déjà envoyée, unique par objet, échéance et palier | — |

### Événements (`apps/events`)

| Table | Rôle | Relations |
|---|---|---|
| `events_space` | Espace simple ou réunion : code unique, équipements, horaires, heure limite de bruit, état | → core_establishment, → core_storedfile |
| `events_spacepart` | Espace simple contenu dans une réunion | → space (réunion), → space (simple) |
| `events_spacelayout` | Capacité, montage et démontage d'une disposition, unique par espace | → space |
| `events_spacerate` | Prix de location saisi : unité, saison, jours, devise | → space |
| `events_spacephoto` | Photo d'un espace | → space, → core_storedfile |
| `events_resource` | Matériel mobile compté en quantité | → core_establishment |
| `events_booking` | Dossier : numéro, client, type, dates, personnes attendues, garanties et venues, état, confirmation, début, retour du matériel, annulation, bilan figé à la facture ; une option a toujours une échéance, un événement confirmé un nombre garanti (contraintes) | → core_establishment, → socle_customer, → core_user, → socle_invoice (pénalité, facture finale) |
| `events_slot` | Créneau d'un espace : événement d'un dossier, usage interne ou travaux ; date d'exploitation du début | → booking, → space, → core_user |
| `events_occupation` | Une ligne par espace simple occupé, montage et démontage compris ; **deux lignes qui bloquent ne se chevauchent jamais** (`events_no_overlap`, exclusion GiST) | → slot, → space |
| `events_resourceuse` | Quantité de matériel demandée par un créneau | → slot, → resource |
| `events_service` | Prestation réutilisable : type, prix et coût habituels, famille de vente | → core_establishment |
| `events_package`, `events_packageline` | Forfait et ses prestations, avec un prix propre facultatif | → core_establishment ; → package, → service |
| `events_terms` | Échéancier, barème d'annulation, règles et conditions ; une seule proposée d'office | → core_establishment |
| `events_quote` | Version d'un devis ; **figée une fois envoyée** (déclencheur `events_quote_frozen`), un seul brouillon et une seule acceptée par dossier | → booking, → terms, → core_storedfile (devis, accord, contrat) |
| `events_quoteline` | Ligne d'une version : quantité, prix, remise, famille de vente, coût ; figée avec elle (`events_quote_line_frozen`) | → quote, → service |
| `events_quotesending` | Remise d'une version au client : moyen, adresse, état | → quote, → core_user |
| `events_instalment` | Échéance du contrat signé : montant, date, retard signalé ; ce qui est reçu se lit sur les encaissements | → booking |
| `events_depositreminder` | Relance d'acompte par e-mail, avec copie du montant et de la date | → booking, → core_user |
| `events_supplement` | Prestation ajoutée au compte, hors devis ; coût, s'il est connu | → booking, → core_user |
| `events_teammember` | Personne d'une équipe (salle, cuisine, technique, hébergement) d'un établissement | → core_establishment, → core_user |
| `events_sheet` | Version d'une fiche d'exécution : copie du dossier, équipes concernées ; **figée une fois diffusée** (`events_sheet_frozen`), un seul brouillon et une seule diffusée par dossier | → booking, → core_user |
| `events_sheetitem` | Étape, consigne, allergie ou personnel demandé d'une version ; ensuite, seul son texte peut s'effacer (`events_sheet_item_frozen`) | → sheet |
| `events_sheetack` | Lecture d'une version confirmée par une personne pour son équipe | → sheet, → core_user |
| `events_stepdone` | Étape faite, gardée d'une version à l'autre | → booking, → core_user |
| `events_lodging` | Contingent demandé à l'hôtel : facturation, date de libération, réponse ; un par dossier | → booking |
| `events_lodgingline` | Chambres d'un type et de mêmes dates : prix négocié, demandées, accordées, rendues, motif ; type et plan cités sans clé étrangère | → lodging |
| `events_tabplan` | Consommations réglées pour un dossier : limite du compte de l'organisateur | → booking |
| `events_tabitem` | Article de la carte compris dans le forfait : quantité, au total ou par personne, déjà servi ; article cité sans clé étrangère | → tabplan |
| `events_tabcharge` | Addition portée au compte, une seule fois : lignes, prix, taxes et coûts copiés, part au-delà de la limite et accord ; **figée** (`events_tab_charge_frozen`), elle s'annule | → booking, → core_user |

### Blanchisserie (`apps/laundry`)

| Table | Rôle | Relations |
|---|---|---|
| `laundry_linentype` | Type de linge : nom, taille, couleur (uniques ensemble), durée de vie, coût de remplacement, uniforme ou non ; article du Stock cité sans clé étrangère | → core_establishment |
| `laundry_allotment` | Dotation d'un type par chambre, type de chambre, table, personne ou autre ; type de chambre cité sans clé étrangère | → linentype |
| `laundry_place` | Lieu du linge ; son état est celui du linge qui s'y trouve ; prestataire et prix convenu d'un lieu de lavage (fournisseur cité sans clé étrangère) ; sert aux chambres après le ménage, pour un étage ou tous | → core_establishment |
| `laundry_balance` | Quantité d'un type dans un lieu, jamais négative | → linentype, → place |
| `laundry_movement` | Mouvement : entrée, déplacement, sortie, écart d'inventaire ou annulation, états et coût copiés ; **immuable** (`movement_frozen`), un geste ne compte qu'une fois | → core_establishment, → linentype, → place (départ, arrivée), → movement (annulé), → core_user |
| `laundry_discard` | Sortie demandée : cause, motif, décision d'une autre personne ; **figée une fois décidée** (`discard_frozen`) | → linentype, → place, → movement, → batchline (linge abîmé ou perdu au lavage), → core_user |
| `laundry_count` | Inventaire d'un lieu, un seul en cours par lieu ; **figé une fois clos** (`count_frozen`) | → core_establishment, → place, → core_user |
| `laundry_countline` | Type compté : quantité, quantité annoncée à cet instant, motif ; figée avec l'inventaire (`countline_frozen`) | → count, → linentype, → core_user |
| `laundry_batch` | Lot de lavage : lieux, poids, retour prévu, prestataire et prix copiés au départ, facture des Achats citée sans clé étrangère ; **figé une fois clos ou annulé**, sauf sa facture (`batch_frozen`) | → core_establishment, → place (départ, lavage), → core_user |
| `laundry_batchline` | Type d'un lot : envoyé = propre + à relaver + abîmé + manquant (contrainte), excédent à part, manquants revenus ; **quantités figées après le départ, puis après le retour** (`batchline_frozen`) | → batch, → linentype |
| `laundry_article` | Article du tarif des clients : nom, famille de vente | → core_establishment |
| `laundry_price` | Prix et délai d'un service (lavage, repassage, nettoyage à sec) pour un article | → article |
| `laundry_ticket` | Linge d'un client : chambre et client copiés, heure promise, règlement, totaux, étapes, remise ; séjour et réservation cités sans clé étrangère ; **figé une fois terminé**, règlement et facture figés dès qu'ils sont fixés (`ticket_frozen`) ; un dépôt renvoyé ne compte qu'une fois | → core_establishment, → socle_customer, → socle_invoice, → core_user |
| `laundry_ticketline` | Article d'un ticket : état au dépôt, prix et taxes copiés ; **figé après la confirmation** (`ticketline_frozen`), une correction le retire et en écrit un autre | → ticket, → article |
| `laundry_ticketphoto` | Photo au dépôt ou d'un dommage | → ticket, → core_storedfile, → core_user |
| `laundry_claim` | Perte ou dommage : déclaration, décision, réduction, avoir ; **figée une fois décidée** (`claim_frozen`) | → ticket, → ticketline, → socle_invoice (avoir), → core_user |
| `laundry_program` | Programme de lavage : dose par kilo ou par cycle | → core_establishment |
| `laundry_programproduct` | Dose d'un produit ; article du Stock cité sans clé étrangère, ou nom libre | → program |
| `laundry_batchproduct` | Produit versé dans un lot : prévu, versé, dépôt et coût copiés ; **immuable** (`batchproduct_frozen`) | → batch |
| `laundry_roomchange` | Linge déplacé après un ménage, une fois par tâche : voulu, posé, repris, manque ; tâche citée sans clé étrangère ; **immuable** (`roomchange_frozen`) | → core_establishment |
| `laundry_uniformissue` | Uniforme remis : personne, signature, quantité rendue et perdue ; **la remise est figée** (`uniformissue_frozen`) | → linentype, → place, → core_membership, → core_storedfile |
| `laundry_linenpurchase` | Linge demandé aux Achats ; demande citée sans clé étrangère | → linentype |

### Ressources humaines (`apps/hr`)

| Table | Rôle | Relations |
|---|---|---|
| `hr_employee` | Dossier d'un salarié : matricule unique et **figé** (`frozen_number`), nom, téléphone, photo, compte lié au plus une fois, statut | → core_membership, → core_storedfile |
| `hr_employeecounter` | Dernier matricule donné, une ligne par organisation | |
| `hr_employeeprivate` | Données privées en un bloc **chiffré**, une ligne par salarié | → employee |
| `hr_employeebank` | Compte bancaire ou mobile **chiffré**, quatre derniers caractères, proposition et décision ; un seul en vigueur, un seul en attente | → employee, → core_user |
| `hr_department` | Service d'un établissement et son chef ; nom unique parmi les actifs | → core_establishment, → employee |
| `hr_position` | Fonction, commune à l'organisation ; catégorie professionnelle | |
| `hr_assignment` | Affectation : service (dans son établissement), fonction, période ; exclusion : une seule principale par jour (`hr_assignment_one_main`), pas deux fois le même poste (`hr_assignment_once`) ; contrat et mise à disposition | → employee, → core_establishment, → department, → position, → contract |
| `hr_contract` | Contrat de travail avec une société : type, période, essai, statut, contrôles passés outre, fin ; **figé une fois signé** (`contract_frozen`) ; pas deux contrats signés le même jour avec la même société (`hr_contract_once`) | → employee, → core_legalentity, → contract (renouvelé), → core_user |
| `hr_contractversion` | Conditions, puis chaque avenant : fonction, durée du travail, salaire **chiffré**, version signée ; **figée une fois signée** (`contractversion_frozen`, fichier joint une fois) | → contract, → position, → core_storedfile, → core_user |
| `hr_contractsuspension` | Période de suspension, sans motif | → contract |
| `hr_employeedocument` | Pièce du dossier : catégorie, validité, fichier | → employee, → core_storedfile, → core_user |
| `hr_socialrule` | Règle sociale validée : pays, valeur, période, source ; **figée**, sauf retrait (`socialrule_frozen`) ; une seule par jour et par société (`hr_social_rule_once`) | → core_legalentity, → core_user |
| `hr_documenttemplate` | Texte d'un contrat, d'un avenant ou d'une attestation, écrit par l'organisation | |
| `hr_deadlinenotice` | Alerte d'échéance déjà envoyée, une par palier | |
| `hr_shiftpattern` | Horaire type d'un établissement : lettre, une ou deux parties | → core_establishment |
| `hr_staffingneed` | Besoin d'un service : jour, plage, fonction facultative, nombre, et la prévision dont il vient (`source`, `suggested`) | → department, → position |
| `hr_schedule` | Semaine d'un service, par version : brouillon, publié ou remplacé, contrôles passés outre ; un seul brouillon et un seul publié ; **figé une fois publié** (`schedule_frozen`) | → department, → core_user |
| `hr_shift` | Créneau, avec ou sans personne, renfort et accord ; **figé avec son planning** (`shift_frozen`) ; deux créneaux en vigueur d'une personne ne se chevauchent pas (`hr_shift_once`) | → schedule, → employee, → position, → core_user |
| `hr_schedulenotice` | Personne touchée par une publication, tardive ou non, et sa confirmation | → schedule, → employee |
| `hr_absencetype` | Type d'absence, fourni ou ajouté : compteur, jours par événement, justificatif, paie, discrétion | |
| `hr_holiday` | Jour férié saisi, pour l'organisation ou un établissement | → core_establishment |
| `hr_closedperiod` | Congés fermés ou limités, pour un service ou l'établissement | → core_establishment, → department |
| `hr_leaverequest` | Demande : dates, jours décomptés, premier et second accord, dates proposées, justificatif « reçu le » ; deux absences accordées ne se chevauchent pas (`hr_leave_request_once`) | → employee, → absencetype, → department, → core_user |
| `hr_leavemovement` | Ligne d'un compteur : reprise, acquisition, pris, rendu, ajustement, repos travaillé, solde transmis au départ ; **immuable** (`leavemovement_frozen`) ; une acquisition par contrat et par mois, une reprise par compteur | → employee, → contract, → leaverequest, → timesheetday, → core_user |
| `hr_clockterminal` | Tablette de pointage : empreintes du code d'association et de la clé, clé privée chiffrée, pointages en attente ; lisible par son empreinte avant tout contexte (`by_token`) | → establishment |
| `hr_clockcode` | Code personnel haché, provisoire ou choisi ; un par salarié | → employee |
| `hr_clockattempt` | Erreurs de code et blocage, par salarié et par tablette | → employee, → clockterminal |
| `hr_timeentry` | Pointage ou correction ; **immuable** (`hr_timeentry_frozen`) ; un geste une fois (`idempotency_key`), une ligne remplacée une fois | → employee, → establishment, → clockterminal, → timeentry, → core_user |
| `hr_timesheetday` | Journée d'un salarié dans un service : décisions, jour de repos déclaré, chiffres et heures réelles figés à la validation, contestation ; le classement n'est pas stocké (décision 0100) ; créée à la première décision | → employee, → department, → contract, → core_user |
| `hr_payrollperiod` | Période de paie d'une société : numéro, dates, état ; ni chevauchement (`hr_payroll_period_once`) ni deux périodes en cours ; **figée une fois clôturée** (`payrollperiod_frozen`) | → core_legalentity, → core_user |
| `hr_payrollwaiver` | Personne pour qui la clôture n'attend pas, avec le motif | → payrollperiod, → employee, → core_user |
| `hr_payrollrubric` | Prime, indemnité, acompte, avance ou retenue ; nom unique parmi les actives | |
| `hr_payrollentry` | Montant saisi : dates, répétition, pièce, accord ; **figé une fois accordé**, sauf fin et annulation (`payrollentry_frozen`) | → employee, → core_legalentity, → contract, → payrollrubric, → core_storedfile, → core_user |
| `hr_payrollitem` | Ligne transmise : élément, valeur, unité, origine et période du fait ; **immuable** (`payrollitem_frozen`) | → payrollperiod (deux fois), → employee, → contract |
| `hr_payrollcode` | Code d'un élément dans le logiciel de paie d'une société | → core_legalentity |
| `hr_payrollexport` | Export numéroté : motif, options, empreinte ; **figé**, seul le fichier s'efface (`payrollexport_frozen`) | → payrollperiod, → core_storedfile, → core_user |
| `hr_training` | Formation ou certification : nom, validité en mois facultative | |
| `hr_trainingrequirement` | Exigence d'une formation pour une fonction ou un service, avec son effet au planning | → training, → position, → department |
| `hr_trainingsession` | Séance : date, formateur, lieu, coût et devise, état | → training, → core_establishment |
| `hr_trainingattendee` | Participant d'une séance et sa présence | → trainingsession, → employee |
| `hr_certificate` | Certificat : dates, organisme, fichier ; **figé**, sauf retrait et fichier joint une fois (`certificate_frozen`) | → employee, → training, → trainingsession, → core_storedfile |
| `hr_issueditem` | Objet remis, puis rendu ou non rendu avec une explication | → employee, → core_user |
| `hr_journeystep` | Tâche type d'une arrivée ou d'un départ : responsable, décalage en jours | → position, → employee |
| `hr_journey` | Arrivée ou départ : jour, motif, état, fin d'accès, et de quoi annuler un départ (`restore`) | → employee, → contract, → core_user |
| `hr_journeytask` | Tâche à faire : responsable, date, clôture ou motif d'abandon | → journey, → employee, → core_user |
| `hr_staffingrule` | Comment un service déduit son besoin d'une prévision : points, capacité, heures ; point de vente cité sans clé étrangère | → department, → position |
| `hr_shiftswap` | Échange proposé, accepté, puis validé ; un seul ouvert par créneau | → shift (deux fois), → employee (deux fois), → core_user |
| `hr_tiprule` | Règle de partage des pourboires d'un lieu à partir d'un jour | → core_establishment, → core_user |
| `hr_tipruledepartment`, `hr_tipruleweight` | Services qui partagent ; coefficient par fonction | → tiprule, → department ou → position |
| `hr_tippool` | Pourboires d'une période : calculés, puis répartis et **figés** | → core_establishment, → core_user |
| `hr_tipline` | Encaissement ou reprise ; un encaissement n'est réparti qu'une fois (`hr_tip_line_once`) | → tippool, → employee |
| `hr_tipshare` | Part d'une personne, reprise par la paie de la société | → tippool, → employee, → core_legalentity, → contract |

### Relation client (`apps/crm`)

Aucun nom, numéro ni adresse : un contact n'est cité que par une empreinte à clé.

| Table | Rôle | Relations |
|---|---|---|
| `crm_consenttext` | Texte d'accord : usage, langue, version ; **figé une fois publié**, sauf son retrait (`text_frozen`) | → core_user |
| `crm_textsender` | Société citée par un texte ; figée avec lui (`sender_frozen`) | → consenttext, → core_legalentity |
| `crm_consentevent` | Journal des accords, refus et retraits ; **immuable** (`event_frozen`) | → socle_customer, → core_legalentity, → consenttext, → core_establishment, → consentpaper, → core_user |
| `crm_consentpaper` | Fiche signée ; **immuable** (`paper_frozen`) | → socle_customer, → core_storedfile, → core_user |
| `crm_suppression` | Liste d'opposition : empreinte, canal, usage, société ; ne s'efface pas, se lève une fois (`suppression_frozen`) | → core_legalentity, → consentevent |
| `crm_preferencelink` | Lien personnel d'un client, empreinte du jeton et du contact qui l'a reçu ; lisible sans organisation par le seul jeton exact (`token_select`) | → socle_customer, → core_establishment |
| `crm_consentpass` | Question passée pour une visite ; réservation citée sans clé étrangère | → socle_customer, → core_user |
| `crm_customerprofile` | Prolongement d'une fiche, né au premier fait ; aucune identité ; jour et mois d'anniversaire donnés par le client | → socle_customer |
| `crm_customerfact` | Fait copié d'un module : réservation, séjour (sorte de vente, type de chambre, payeur), repas (point de vente), événement, facture ; objet d'origine cité sans clé étrangère ; sans profil après une anonymisation | → customerprofile, → core_establishment, → socle_customer (payeur) |
| `crm_customermetric` | Mesures d'un profil dans un établissement | → customerprofile, → core_establishment |
| `crm_preferencetype` | Valeur ajoutée au catalogue des préférences, ou valeur fournie retirée | → core_user |
| `crm_customerpreference` | Préférence d'un client : code du catalogue, source, jours d'observation, confirmation | → socle_customer, → core_establishment, → core_user |
| `crm_customernote` | Remarque ; corrigée 24 h, puis **figée** : remplacée ou masquée (`note_frozen`) | → socle_customer, → core_establishment, → customernote, → core_user |
| `crm_datarequest` | Demande d'accès ou d'effacement, son échéance et sa réponse | → socle_customer, → core_establishment, → core_user |
| `crm_complaint` | Réclamation : parole du client **figée** (`complaint_frozen`), priorité, échéances, responsable, personne mise en cause, cause ; demande de maintenance citée sans clé étrangère | → core_establishment, → socle_customer, → core_user |
| `crm_complaintstep` | Journal d'une réclamation ; **immuable**, sauf l'effacement de son texte (`step_frozen`) | → complaint, → core_user |
| `crm_complaintgesture` | Geste commercial demandé, sa valeur, son accord et la référence où il a été fait ; un seul en attente par dossier | → complaint, → core_user |
| `crm_complaintphoto` | Photo d'une réclamation, effacée à l'anonymisation | → complaint, → core_storedfile, → core_user |
| `crm_segment` | Règle qui désigne des clients (JSON relu), version de la règle, taille au dernier calcul ; sans établissement : tout le groupe | → core_establishment |
| `crm_segmentmember` | Passage d'un client dans un segment, daté ; une seule présence ouverte à la fois | → segment, → socle_customer |
| `crm_segmentlist` | Segment figé un jour donné, avec sa règle de ce jour | → segment, → core_user |
| `crm_segmentlistentry` | Client d'une liste figée, effacé à l'anonymisation | → segmentlist, → socle_customer |
| `crm_mailsender` | Adresse d'envoi d'un établissement et dernier contrôle de son domaine | → core_establishment |
| `crm_mailimage` | Image d'un message, redessinée à la réception | → core_storedfile |
| `crm_mailtemplate` | Modèle de message et son brouillon | |
| `crm_mailtemplateversion` | Texte publié d'un modèle ; **immuable** (`version_frozen`) | → mailtemplate, → core_user |
| `crm_campaign` | Campagne, ou message automatique (`trigger`, une seule version active par établissement) : audience, message, offre, code unique, statut ; message **figé** après le lancement (`campaign_frozen`) | → core_establishment, → segment, → segmentlist, → mailtemplateversion, → core_user |
| `crm_message` | Message à une personne, une fois par campagne et par fait déclencheur (`occasion`) ; refusé par la base s'il part sans accord ; client vidé à l'anonymisation | → campaign, → socle_customer, → consentevent |
| `crm_messageevent` | Retour du prestataire ou clic ; **immuable** (`event_frozen`) | → message |
| `crm_survey` | Questionnaire : variante, trois thèmes, jeton du QR code ; thèmes **figés** une fois actif (`survey_frozen`) | → core_establishment |
| `crm_surveyinvitation` | Lien personnel de 30 jours, une réponse ; jeton gardé par son empreinte | → survey, → message, → socle_customer |
| `crm_surveyresponse` | Réponse : note 0 à 10, trois notes 1 à 5, commentaire ; **figée**, se masque (`response_frozen`) | → survey, → surveyinvitation, → socle_customer, → complaint |
| `crm_review` | Avis public saisi ou importé, unique par empreinte ; **figé**, se masque (`review_frozen`) | → core_establishment, → socle_customer, → complaint |
| `crm_deadcontact` | Empreinte d'une adresse rejetée définitivement | |
| `crm_loyaltyprogram` | Programme de fidélité, un par organisation : nom, fin annoncée | |
| `crm_loyaltyversion` | Règles, niveaux et règlement datés ; numéro 0 = brouillon ; **figée** une fois publiée | → loyaltyprogram |
| `crm_loyaltyhouse` | Établissement participant : premier et dernier jour | → core_establishment |
| `crm_loyaltyaccount` | Compte d'un membre : numéro, niveau, règlement accepté ; un seul ouvert par client ; **le solde n'y est pas** | → socle_customer, → loyaltyversion, → loyaltyaccount (`merged_into`) |
| `crm_loyaltystep` | Niveaux successifs ; **immuable** | → loyaltyaccount |
| `crm_loyaltymovement` | Grand livre des points (gain, reprise, utilisation, restitution, expiration…) ; unique par `(kind, source_ref)` ; **immuable**, sauf le motif qui s'efface | → loyaltyaccount, → loyaltyversion |
| `crm_loyaltyadjustment` | Ajustement demandé et sa réponse | → loyaltyaccount, → core_establishment |
| `crm_loyaltyhold` | Points réservés sur une addition ou un folio, preuve et empreinte du code ; **figée** une fois consommée, libérée ou expirée | → loyaltyaccount, → loyaltyversion, → core_establishment |
| `crm_loyaltyvalue` | Valeur des points non utilisés à la fin d'un mois, une ligne par mois ; **immuable** | |

## Migrations

- Ordre : migration générée (`00xx_<sujet>.py`), puis migration SQL d'isolation
  (`00xx_isolation_<sujet>.py`) qui pose RLS, clés composées et déclencheurs.
- Toujours appliquées avec le compte propriétaire :
  `DJANGO_DEBUG=1 DJANGO_DB_ROLE=owner .venv/Scripts/python manage.py migrate`.
- Vérification : `manage.py makemigrations --check --dry-run` (aussi en CI).
- Les rôles modèles changent avec `TEMPLATE_VERSION` (catalogue) : lancer ensuite
  `manage.py mettre_a_jour_roles_modeles`.
