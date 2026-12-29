# Modules

Le produit est découpé en trois couches : le **CORE** (socle technique commun), le **Socle
partagé** (données métier communes aux modules qui facturent) et les **modules métier**,
activables par organisation et par établissement.

Voir aussi : [ARCHITECTURE.md](ARCHITECTURE.md), [DATABASE.md](DATABASE.md),
[DECISIONS.md](DECISIONS.md).

## Règles de dépendance

- **Le CORE ne dépend d'aucun module** : aucun fichier de `apps/core` (hors tests) n'importe
  `apps.socle` ou un module (`test_core_never_imports_the_socle`). Les modules sont découverts
  par leur `manifest.py`.
- Les modules utilisent le CORE et le Socle **par leurs services** (`apps/<app>/services/`),
  jamais en écrivant directement dans leurs tables.
- Un module ne calcule jamais ses taxes ni ne numérote ses pièces lui-même : il passe par
  `socle/services/taxes.calculate` et `core/services/sequences`.
- Dépendances entre modules déclarées dans le manifeste (`requires`, `optional`). Le démarrage
  échoue sur un doublon, une dépendance inconnue ou un cycle. Une désactivation est refusée si
  un module actif en dépend.

## Manifeste d'un module

`apps/core/manifest.py` définit `Manifest`, `Permission` (via `declare`), `Menu`, `Setting`,
`SequenceType`. Un manifeste déclare : code, nom, version, statut, dépendances obligatoires et
facultatives, types d'établissement compatibles et suggérés, `bills` (le module facture),
permissions (portée organisation ou établissement, sensibles, à plafond), menus, paramètres,
types de numérotation, et des fonctions facultatives : `initialise(establishment_id)` (données par
défaut, rejouable, exécutée dans la transaction d'activation) et `blockers(establishment_id)`
(opérations en cours qui empêchent la désactivation). `discard(establishment_id)` efface ces
données par défaut quand un établissement resté brouillon est supprimé.

Cycle d'un module dans un établissement : inactif → actif → lecture seule → inactif.
Fin de souscription : 30 jours de lecture seule, puis inactif (calculé à la lecture).

## CORE (`apps/core`) — livré, lots 0 à 6

| Domaine | Responsabilités | Services principaux |
|---|---|---|
| Tenant et isolation | Organisations, contexte de requête, RLS | `organisations`, `context.py`, `tenant.py` |
| Identité | Comptes, connexion, double authentification TOTP, invitations, mots de passe, sessions | `accounts`, `identity`, `mfa`, `tokens`, `sessions`, `users` |
| Droits | Catalogue des permissions, rôles, affectations, droit détenu et droit effectif, protection contre l'élévation | `roles`, `rights` |
| Structure | Entités juridiques, établissements (brouillon, actif, suspendu, fermé), logo des documents | `legal_entities`, `establishments`, `logos` (décision 0044) |
| Modules | Souscriptions, activation et désactivation par établissement | `modules` |
| Paramètres | Valeurs plateforme / organisation / établissement, verrous, règles de sécurité qui ne s'assouplissent pas, secrets chiffrés | `parameters` |
| Numérotation | Compteurs par établissement, type et exercice, pris dans la transaction | `sequences` |
| Audit | Journal en ajout seul, avant/après, export CSV | `audit` |
| Temps réel | Table d'envoi, WebSocket, notifications | `events`, `notifications`, `realtime.py` |
| Événements métier | Publication dans la transaction du fait, livraison aux lecteurs jusqu'à accusé (`Subscription` dans les manifestes) | `domain_events` |
| Console Nodinno | Organisations, souscriptions, personnel, accès support | `platform`, `support` |
| Fichiers | Stockage chiffré, empreinte SHA-256 | `files` |
| E-mails | Envoi par Celery | `mail` |

Rôles modèles (`catalogue.TEMPLATES`, `TEMPLATE_VERSION = 64`) : Administrateur Organisation
(tout le catalogue, verrouillé), Directeur, Réceptionniste, Comptable, Magasinier, Serveur,
Technicien, Gouvernante, Femme de chambre, Chef comptable, Expert-comptable externe (date de fin exigée). `manage.py mettre_a_jour_roles_modeles` met à jour
les rôles non modifiés et crée les rôles modèles ajoutés au catalogue.

Commandes : `creer_organisation`, `souscrire_module`, `creer_etablissement`,
`creer_utilisateur`, `creer_personnel_plateforme`, `parametre_plateforme`,
`mettre_a_jour_roles_modeles`.

## Socle partagé (`apps/socle`) — livré (lots L1 à L7)

Code `socle`. Ce n'est pas un module du catalogue : il est utilisable dans un établissement dès
qu'un module qui facture ou achète (`bills=True` : PMS, POS, Achats, Événements, Blanchisserie) y est actif.
Routes sous `/api/v1/socle/`, avec `X-Establishment-Id`. Codes en anglais, interface en
français (`customer` = client, `invoice` = facture).

| Lot | Contenu | État |
|---|---|---|
| L1 | Clients : fiche, contacts, adresses, données sensibles chiffrées, doublons, client de passage, archivage, anonymisation | Livré |
| L2 | Devises, taux de change, familles de vente, taxes datées, exonérations, calcul des taxes, profil pays RDC | Livré |
| L3 | Factures : brouillon, émission, numérotation, immuabilité, antidatage, remises et approbation, PDF, modèles de documents, facture partagée entre payeurs | Livré |
| L4 | Encaissements, affectations, acomptes, compte client, reçu, clé d'idempotence | Livré |
| L5 | Avoirs, remboursements, contrepassations | Livré |
| L6 | Sessions de caisse, espèces multi-devises, bons cadeaux | Livré |
| L7 | Événements publiés, rapprochement, fusion de clients, adaptateur de certification | Livré (certification désactivée par défaut) |

Le PMS a besoin au minimum de L1 à L4 ; le POS ajoute L6 (spécifications du Socle).
La facture partagée entre payeurs (section 5.5, E47), rattachée à aucun lot dans les
spécifications, a été ajoutée au lot L3 (décision 0015).

Services exposés aux modules :
- `services/customers.py` : `find_or_create`, `walk_in`, `search`, `resolve`.
- `services/money.py` : devises, arrondi, taux, `convert`.
- `services/taxes.py` : `calculate` (service de calcul unique), `applicable`.
- `services/invoices.py` : `create_draft`, `update_draft`, `issue`, `request_approval`,
  `decide`, `render_pdf`, `continuity`.
- `services/payments.py` : `record` (enregistrer_paiement, poster_acompte), `validate`,
  `allocate`, `release`, `reverse`, `refund`, `decide_refund`, `account`,
  rendu de monnaie en espèces.
- `services/cash.py` : caisses, `open`, `current` (session_ouverte), `add_movement`,
  `start_closing`, `close`, `validate`, `expected`, `open_sessions` (pour le PMS).
- `services/gift_cards.py` : `sell`, `find`, `balance`, `redeem` (via un encaissement),
  `document` (bon à offrir en PDF, décision 0042).
- `services/customers.py` : aussi `merge`, `duplicate_pairs`, `MERGE_HANDLERS`.
- `services/reconciliation.py` : `import_statement`, `match`, `unmatch`, `suggestions`.
- `services/published.py` : contenu de chaque événement métier publié.
- `certification.py` : interface d'adaptateur, `SimulatedAdapter`.
- `services/invoices.py` : `credit` (avoir sur une facture émise), `plan_split`,
  `split_preview`, `issue_split` (facture partagée), `create_from_lines` (facture précalculée
  d'un folio du PMS, décision 0022).
- `services/documents.py` : `letterhead` (mentions légales et modèle d'un document de module).
- `services/languages.py` : langue des documents remis au client, `code`, `of`, `say`, `day` (décisions 0036 et 0037).
- `services/cash_reports.py` : `report`, rapport de caisse d'une session fermée (décision 0039).
- `services/exports.py` : `invoices`, `receipts`, `cash_sessions`, classeurs d'une période ; écrits par `core/services/spreadsheet.py` (décision 0040).
- `services/statements.py` : relevé de compte client, `accounts` (écran) et `document` (PDF) (décision 0038).
- `services/statement_sendings.py` : envoi du relevé par e-mail (`create`, `deliver`), envoi groupé (`owing`, `create_many`), tâche `redispatch_statements` chaque minute (décisions 0041 et 0045).
- `services/reminders.py` : relances (`overview`, `prepare`, `create`, `pause`, `resume`, `retry`),
  décision 0028 ; tâches `redispatch_reminders` (chaque minute) et `notify_due_reminders`
  (chaque jour). Tout e-mail suivi passe par `core/services/outgoing.py`.

Permissions : `customer.*` (view, create, edit, sensitive, merge, anonymise), `invoice.*`
(view, create, cancel, discount à plafond, issue, backdate), `document_template.manage`,
`tax.manage`, `currency.manage`, `payment.*` (view, create, reverse, refund),
`payment_method.manage`, `credit_note.create`, `cash.use`, `cash.validate`,
`gift_card.manage`, `payment.reconcile`.
Paramètres : `socle.payment_days` (30 par défaut), `socle.refund_approval_threshold` (100),
`socle.cash_discrepancy_threshold` (5), `socle.blind_count` (oui), `socle.max_session_hours`
(24), `socle.cash_receipt_threshold` (50).
Numérotations : `invoice` et `credit_note` (fiscales), `payment` (`ENC-…`).
Écrans : `/clients`, `/factures`, `/encaissements`, `/approbations`, `/modeles-documents`,
`/moyens-paiement`, `/remboursements`, `/caisse`, `/caisses-a-valider`, `/bons-cadeaux`,
`/rapprochement`, `/clients/doublons`, `/taxes`, `/devises`, `/relances`, `/releves`.

## PMS (`apps/pms`) — livré (lots P-L1 à P-L10)

Module « Hébergement », proposé aux hôtels ; il facture, donc active le Socle. Routes sous
`/api/v1/pms/`. Décisions B1 à B9 et plan des lots : décision 0016.

| Lot | Contenu | État |
|---|---|---|
| P-L1 | Parc : types, chambres, équipements, communications, mises hors service | Livré |
| P-L2 | Tarifs, saisons, restrictions, calcul du prix | Livré |
| P-L3 | Disponibilité, réservations, protection contre la sur-réservation | Livré |
| P-L4 | Planning graphique | Livré |
| P-L5 | Arrivée, séjour, changement de chambre, départ | Livré |
| P-L6 | Folio, charges, facturation via le Socle | Livré |
| P-L7 | Housekeeping | Livré |
| P-L8 | Clôture de journée et rapports | Livré |
| P-L9 | Agences, comptes société, groupes, liste d'attente | Livré |
| P-L10 | Pré-enregistrement, objets trouvés, vigilance | Livré |

Services : `services/rooms.py` (`create_type`, `create_room`, `change_type`, `type_on`,
`block`, `release`, `blocked_on`, `connect`) ; points d'extension `BLOCK_CONFLICTS` et
`ARCHIVE_BLOCKERS` pour les lots suivants ; `services/tariffs.py` (sources, plans, saisons,
`set_rate`, suppléments, restrictions, `RATE_IMPACT`) ; `services/pricing.py` (`quote`, le
calcul unique du prix, et `violations`) ; `services/availability.py` (`nightly`, `free_rooms`,
`search`) ; `services/reservations.py` (`create`, `modify`, `confirm`, `assign_room`,
`cancel`, `no_show`, `delete_option`, `expire_options`, `move`) ; `services/planning.py`
(`board`) ; `services/stays.py` (`check_in`, `change_room`, `change_departure`, `check_out`,
`day_lists`) ; `services/folios.py` (`post_nights`, `post_service`, `post_time_supplement`,
`correct`, `transfer`, `balance`, `invoice`, `settle_for_departure`) ;
`services/housekeeping.py` (`plan`, `propose`, `start`, `finish`, `inspect`, `report`, `resolve`,
`board`) ; `rooms.set_cleanliness` (propreté tracée) ; `rooms.today` (date d'exploitation, avancée
par la clôture) ; `services/exports.py` (`operations`, classeur du rapport, décision 0040) ; `services/closing.py` (`checks`, `close`, `figures`, `period`, `balances`,
`remind`) ; `services/agencies.py` (`save_agency`, `sync`, `settle`, `by_source`),
`services/credit.py` (`situation`, `check`, `covers`), `services/groups.py` (`create`, `add_rooms`, `attach`, `detach`,
`set_rooming`, `cancel_rooms`, `check_in_batch`), `services/allotments.py` (contingent pour un autre module, décision 0089 : `choices`,
`request`, `situation`, `postpone`, `release`, `release_due`), `services/waitlist.py` (`add`, `scan`,
`convert`), `services/vigilance.py` (`add`, `state`, `decide`, `check_arrival`),
`services/lost_items.py`, `services/dining.py` (chambre du client pour le point de vente, décision 0052 : `find`, `post`,
`reverse`, `rights`, `use`, `release`, `set_charging`), `services/pre_registration.py` (`send`, `schedule`, `deliver`, `submit`, `approve`, `purge`),
`services/guests.py` (fusion et anonymisation d'un client), `services/health.py` (consignes de santé, décision
0029 : `instructions` pour le personnel, `reveal` journalisé), `services/confirmations.py` (en français ou en anglais, décision 0036)
(`produce`, `send`, `produce_group`, `send_group`, `retry`, `deliver`), `services/registration.py` (fiche d'enregistrement à
signer, décision 0031) et `pdf.py` ; tâches `redispatch_confirmations` (chaque
minute), `send_pre_registrations` (toutes les cinq minutes, décision 0034), `purge_pre_registrations`
(chaque jour), `expire_options` et `release_allotments` (chaque minute) et `remind_late_closures` (chaque heure).
Publie `reservation_group.released` quand des chambres d'un contingent reviennent à la vente.
Permissions : `reservation.*`, `room.view/create/edit/block`, `rate.manage`,
`stay.check_in/check_out`. Désactivation bloquée par les séjours en cours et réservations à
venir (`blockers`). Le module fictif `demo` a été retiré (décision 0019). Paramètres : `pms.check_in_time`, `pms.check_out_time`,
`pms.overbooking_rooms`, `pms.identity_required`, `pms.pre_registration_days`, `pms.early_check_in_percent`,
`pms.late_check_out_percent`, `pms.inspection_required`, `pms.commission_basis`. Numérotations : `reservation`
(`RES-…`) et `reservation_group` (`GRP-…`). Lecteur de `credit_note.issued` (commissions).
Écrans : `/types-chambres`, `/chambres`, `/chambres/:id`, `/tarifs`, `/prix`,
`/aujourdhui`, `/menage`, `/mes-taches`, `/signalements`, `/cloture`, `/rapports`, `/agences`,
`/groupes`, `/groupes/nouveau`, `/groupes/:id`, `/liste-attente`, `/vigilance`,
`/objets-trouves`, `/pre-enregistrement/:token` (publique), `/disponibilite`, `/planning`, `/reservations`, `/reservations/nouvelle`, `/reservations/:id`.

## Point de vente (`apps/pos`) — en cours (lots V-L1 à V-L10 livrés, sans l'impression)

Module « Point de vente », proposé aux restaurants, bars et centres événementiels ; il facture, donc
active le Socle. Routes sous `/api/v1/pos/`. Spécifications et adaptations C1 à C9 : décision 0046.

| Lot | Contenu | État |
|---|---|---|
| V-L1 | Points de vente, postes, terminaux, carte, options (décision 0047) | Livré |
| V-L2 | Plan de salle, commandes, saisie sur tablette (décision 0048) | Livré |
| V-L3 | Envoi, écran de préparation, annulations, code PIN (décision 0049) | Livré |
| V-L3 bis | Agent d'impression (C1, C2) | Attend les modèles d'imprimantes du restaurant pilote |
| V-L4 | Addition, partage, encaissement, ticket, remboursement (décision 0050) | Livré |
| V-L5 | Fin de service, transfert à une autre caisse, pourboires, rapports (décision 0051) | Livré |
| V-L6 | Imputation sur chambre, repas compris dans un séjour (décision 0052) | Livré |
| V-L7 | Remises, offerts, menus, prix par période, tables et fusion (décision 0053) | Livré |
| V-L8 | À emporter, service en chambre, réservations de tables (décision 0054) | Livré |
| V-L9 | Mode hors ligne, synchronisation (décision 0055) | Livré |
| V-L10 | Recettes, coût matière, sorties de stock (décision 0056) | Livré |
| EV-L6 | Commande servie pour un événement : à son compte, ou comprise dans le forfait (décision 0090) | Livré |

Services : `services/recipes.py` (`set_item`, `set_option`, `book`, `ingredients`, `follow` : lecteur `pos.stock` de `order.closed`, `order_line.cancelled` et `bill.refunded`), `services/sync.py` (`receive`, `resolve`, `conflicts`, `check_closing`, `drawer`), `services/reservations.py` (`of_day`, `calendar`, `announced`, `create`, `update`, `seat`, `cancel`, `no_show`, `remind`), `services/discounts.py` (`discount_line`, `discount_bill`, `offer`, `withdraw`), `services/set_menus.py`
(`add`, `remove`), `services/moves.py` (`change_table`, `merge`, `move_lines`, `change_server`),
`services/rooms.py` (`hotel`, `find`, `charge`, `reverse`, `include`, `withdraw`), `services/banquets.py` (`attach`, `situation`, `charge`, `reverse`, `include` : événements), `services/shifts.py` (`check_closing`, `pending`, `transfer`, `transfer_all`), `services/reports.py`
(`of_days`, `of_session`, `freeze`, `document`, `workbook`), `services/outlets.py`, `services/stations.py`, `services/terminals.py` (`create`,
`renew_code`, `pair`, `identify`, `revoke`), `services/menu.py` (familles, groupes d'options, articles,
`set_photo`, `set_availability`, `SaleState` : ce qui empêche de vendre un article maintenant),
`services/clock.py` (`today` : date du PMS s'il est actif, sinon heure de bascule du lieu ; `moment`, `upcoming` : heures du lieu ; `entered` : heure d'une saisie hors ligne),
`services/common.py` (version, unicité, archivage), `services/floor.py` (`plan`, `save`),
`services/orders.py` (`open_order`, `add_line`, `update_line`, `remove_line`, `update`, `cancel`, `summary`,
`sale_menu`, `scheduled`, `place`), `services/preparation.py` (`send`, `board`, `start`, `ready`, `serve`, `hand_over`, `acknowledge`,
`cancel_line`), `services/pins.py` (`define`, `remove`, `login`, `approve`, `acting`),
`services/bills.py` (`create`, `collection`, `settle`, `finish`, `reissue`, `refund`, `note`, `ticket`, `send_invoice`).
Événements `menu_item.sold_out`, `order.opened`, `order_line.cancelled`,
`bill.settled`, `bill.refunded`, `bill.charged_to_event`, `bill.event_charge_reversed`, `order.closed` ; en direct : `menu.changed`, `order.changed`.
Une commande ouverte empêche de désactiver le module. Tâche : `remind_table_reservations` (toutes les 5 minutes).
Permissions : `menu_item.view/edit/set_availability`, `pos_config.manage`, `order.view/create/cancel`,
`order.view_all`, `order.set_price`, `preparation.execute`, `bill.view/create/settle/refund/discount/offer/charge_to_event`, `order.transfer`,
`table_reservation.manage/override`, `sync_conflict.resolve`, `recipe.view/edit` ;
la caisse reste sous `cash.use` et `cash.validate` (C6). Paramètres : `pos.prices_include_tax`,
`pos.terminal_lock_seconds`, `pos.reservation_reminder_hours`, `pos.offline_cash` (non par défaut), `pos.offline_max_hours`. Rôles modèles propres : Chef de salle, Cuisine, Caissier.
Écrans : `/salle`, `/salle/:id`, `/a-emporter`, `/reservations-tables`, `/additions`, `/rapports-de-vente`, `/rapports-de-vente/caisse/:id`, `/preparation`, `/carte`, `/articles-epuises`, `/recettes`, `/points-de-vente`,
`/points-de-vente/:id/plan`, `/terminaux`, `/cet-appareil`, `/codes-pin`, `/synchronisation`.

## Stock (`apps/inventory`) — en cours (articles, dépôts, mouvements : lot V-L10 ; inventaire physique ; rapports ; péremption)

Module « Stock », proposé aux hôtels, restaurants et bars ; il ne facture pas. Routes sous `/api/v1/inventory/`.
Il n'importe ni le point de vente ni le PMS : ils s'abonnent à lui (décisions 0056 à 0058 et 0063).

Services : `services/items.py` (`create`, `update`, `set_archived`, `known`, `rows`, `USES`),
`services/warehouses.py` (`defaults`, `serving`, `create`, `update`, `set_archived`, `USES`),
`services/movements.py` (`record`, `reverse`, `settle` : amène ce qu'une source a sorti à une quantité voulue),
`services/units.py` (`convert`, `compatible`),
`services/counts.py` (`open_count`, `save_lines`, `submit`, `reopen`, `validate`, `cancel`),
`services/reports.py` (`of_period`, `workbook`),
`services/batches.py` (`arriving`, `take`, `put`, `date_stock`, `correct`, `listing`, `remind`). Tâche : `remind_expiries` (chaque heure).
En direct : `stock.changed`. Notifications : `stock.low`, `stock.missing`, `stock.count_ready`, `stock.expiring`, `stock.expired`.
Permissions : `stock_item.view/edit`, `stock_movement.create`, `warehouse.manage`, `stock_count.validate`, `stock_report.view`. Paramètres : `inventory.allow_negative` (non par défaut), `inventory.expiry_alert_days` (7). Écrans : `/stock`, `/mouvements-stock`, `/peremptions`, `/inventaires`, `/inventaires/:id`, `/rapports-de-stock`, `/depots`.
Reste à faire : transfert entre établissements, code-barres, inventaire lot par lot.

## Achats (`apps/purchasing`) — A-L1 à A-L9 livrés

Module « Achats », suggéré aux restaurants ; exige le Stock et active le Socle, dont il lit les devises. Routes sous
`/api/v1/purchasing/` (décisions 0059 à 0062 et 0064 à 0069).

| Lot | Contenu | État |
|---|---|---|
| A-L1 | Fournisseurs, articles fournis, prix convenus, import | Livré |
| A-L2 | Approbation (composant du CORE, décision 0061) | Livré |
| A-L3 | Commandes, versions, taxes d'achat, PDF, envoi | Livré |
| Stock | Péremption (décision 0063) | Livré |
| A-L4 | Réceptions, entrée en stock, contrepassation (décision 0064) | Livré |
| A-L9 | Achat direct, avec sortie de caisse (décision 0065) | Livré |
| A-L5 | Suivi, relances, historique des prix et rapports (décision 0066) | Livré |
| A-L6 | Demandes d'achat et regroupement en commandes (décision 0067) | Livré |
| A-L7 | Factures fournisseurs, rapprochement, échéancier (décision 0068) | Livré |
| A-L8 | Retours, remplacements et avoirs (décision 0069) | Livré |

Services : `services/suppliers.py` (`create`, `update`, `set_open`, `available`, `block`, `merge`, `resolve`, `MERGE_HANDLERS`),
`services/bank.py` (`propose`, `decide`, `reveal`), `services/papers.py` (`add`, `remove`, `remind`),
`services/supplies.py` (`create`, `update`, `add_price`, `end_price`, `best`), `services/imports.py` (`run`), `services/lists.py`.
Commandes : `services/orders.py` (`create`, `update`, `submit`, `decided`, `revise`, `drop_revision`, `confirm`, `close`, `cancel`,
`differences`), `services/order_facts.py` (repères et alertes de l'approbateur), `services/order_documents.py` (bon de commande,
`send`, `deliver`), `pdf.py`. Tâches : `deliver_orders`, `redispatch_orders` (chaque minute). Numérotation : `purchase_order`
(`BC-{ETB}-{YYYY}-{N}`, non fiscale). Paramètres : `purchasing.price_alert_percent` (10), `purchasing.split_window_days` (7).
Événements : `purchasing.order_submitted/approved/sent/closed/cancelled`. Une commande en approbation ou pas soldée empêche de
désactiver le module.
Réceptions : `services/receipts.py` (`create`, `update`, `validate`, `ask`, `reverse`, `set_photo`, `document`),
`services/progress.py` (`accepted`, `state`, `covers`) ; au Stock, `movements.receive` et `movements.withdraw`. Routes
`/deliveries`, `/receipts` et `/direct-purchases`. Numérotation : `goods_receipt` (`BR-{ETB}-{YYYY}-{N}`, non fiscale). Paramètres :
`purchasing.receipt_tolerance_percent` et `purchasing.receipt_weighed_tolerance_percent` (0), `purchasing.blind_receipt` et
`purchasing.receipt_temperature` (non), `purchasing.buyer_may_receive` (oui). Événements : `purchasing.goods_received`,
`purchasing.receipt_reversed`. Permissions : `goods_receipt.view/create/reverse/exceed`, `purchase_order.buy_direct`. Achat direct : plafond
`purchasing.direct_purchase_limit` (zéro : fermé), écran `/commandes-achat/direct`. Notifications : `receipt.validated`,
`receipt.refused`, `receipt.excess`.
Factures : `services/invoices.py` (`create`, `update`, `attach`, `delete`, `match`, `approve`, `ask`, `accept_variance`, `reject`,
`record_payment`, `cancel_payment`, `refresh`, `uncovered`), `services/invoice_facts.py` (`compare`, `offered`, `progress_of`,
`not_invoiced`, `variances`, `schedule`). Routes `/invoices`. Permissions : `supplier_invoice.view/create/approve/accept_variance` (la
dernière avec plafond). Paramètres : `purchasing.invoice_tolerance_percent` (2), `purchasing.invoice_tolerance_amount` (0),
`purchasing.invoice_auto_approve` (non). Événement : `purchasing.supplier_invoice_approved`. Notifications :
`supplier_invoice.ready`, `supplier_invoice.variance_asked`, `supplier_invoice.accepted`. Une facture saisie ou en écart empêche de
désactiver le module.
Retours et avoirs : `services/returns.py` (`create`, `update`, `validate`, `reverse`, `offered`, `no_longer_replaced`, `document`),
`services/credit_notes.py` (`create`, `update`, `attach`, `approve`), `services/credit_facts.py` (`balances`, `expected`) ; au Stock,
`movements.send_back`. Routes `/returns` et `/credit-notes`. Permissions : `supplier_return.view/create` ; les avoirs suivent celles des
factures. Numérotation : `supplier_return` (`RF-{ETB}-{YYYY}-{N}`, non fiscale). Événements : `purchasing.goods_returned`,
`purchasing.return_reversed`, `purchasing.supplier_credit_note_approved`. Notifications : `supplier_return.credit_expected`,
`supplier_return.replacement`. Un retour à valider empêche de désactiver le module et d'archiver son dépôt.
Suivi et rapports : `services/follow.py` (`board`, `overdue`, `warn_late`), `services/reports.py` (`of_period`, `price_history`,
`workbook`), `order_documents.chase`. Routes `/board`, `/reports`, `/reports/export`, `/price-history` et `/orders/{id}/chase`.
Permission : `purchase_report.view`. Tâche horaire : `warn_late_orders`. Notification : `order.late`.
Demandes : `services/requests.py` (`create`, `submit`, `approve`, `reject`, `send_back`, `cancel`, `to_order`, `plan`, `convert`,
`refresh`, `release`, `arrived`, `check`). Routes `/requests`, `/requests/setup`, `/requests/to-order`, `/requests/plan`,
`/requests/convert` et `/request-files`. Permissions : `purchase_request.view/create/cancel/approve`. Paramètre :
`purchasing.request_required` (non). Numérotation : `purchase_request` (`DA-{ETB}-{YYYY}-{N}`, non fiscale). Notifications :
`request.submitted`, `request.submitted_urgent`, `request.approved`, `request.reduced`, `request.refused`, `request.returned`,
`request.cancelled`, `request.arrived`, `request.to_order_urgent`.
Tâche quotidienne : `remind_documents`. En direct : `purchasing.changed`. Notifications : `supplier.bank_pending`, `supplier.document_expiring`.
Permissions : `supplier.view/create/edit/block/archive/merge/view_bank/edit_bank/approve_bank`, `supplier_price.view/edit`,
`purchase_config.manage`, `purchase_order.view/create/edit/cancel/send/close/approve`. Rôle modèle propre : Acheteur.
Approbations : `core/services/approvals.py` (`submit`, `decide`, `cancel`, `for_object`, `set_policy`, `delegate`,
`remind`), type `purchase_order`, routes `/api/v1/approvals`, `/approval-policies` et `/approval-delegations`, événement
`approval.changed`, tâche `remind_approvals` (toutes les 15 minutes), écrans `/a-approuver` et `/circuits-approbation`.
Écrans : `/suivi-achats`, `/rapports-achats`, `/historique-prix`, `/demandes-achat`, `/demandes-achat/:id`, `/demandes-a-commander`, `/commandes-achat`, `/commandes-achat/:id`, `/receptions`, `/receptions/:id`, `/factures-fournisseurs`, `/factures-fournisseurs/:id`, `/retours-fournisseurs`, `/retours-fournisseurs/:id`, `/retours-fournisseurs/avoirs/:id`, `/fournisseurs`, `/fournisseurs/:id`, `/prix-fournisseurs`, `/reglages-achats`.

## Comptabilité (`apps/accounting`) — C-L1 à C-L10 livrés

Module `accounting`, sans dépendance obligatoire. Un dossier par entité juridique, désigné par l'établissement actif.
Routes sous `/api/v1/accounting/` (décisions 0070 à 0079).

| Lot | Contenu | État |
|---|---|---|
| C-L1 | Dossier, import du plan, journaux, exercices et périodes, deux rôles | Livré |
| C-L2 | Écritures, validation à deux, numéros et empreintes, corrections, extournes, tiers, services, balance, grand livre, exports | Livré |
| C-L3 | Pièces reçues du Socle et du PMS, règles d'imputation testées et publiées à deux, anomalies, regroupement, contrôles de fermeture | Livré |
| C-L4 | Lettrage automatique et manuel, écarts de change et de règlement, balance âgée, reprise des soldes, tiers fusionnés | Livré |
| C-L5 | Schémas des achats et du stock, nature des familles d'articles, factures de frais, règlements des fournisseurs, écart de stock à la clôture | Livré |
| C-L6 | Bilan, compte de résultat, table de correspondance, livres en PDF, clôture informatique à deux, rappel de la date limite | Livré |
| C-L7 | Relevés de banque et de monnaie électronique, pointage, versements de cartes, état de rapprochement, détail et déclarations de taxe | Livré |
| C-L8 | Clés, répartitions et reclassements, résultat de l'hôtel par service, exports Excel et par modèle de colonnes, dossier de révision | Livré |
| C-L9 | Travaux d'inventaire, clôture annuelle à deux, à-nouveaux, affectation du résultat, flux de trésorerie, notes annexes | Livré |
| C-L10 | Immobilisations, dotations, inventaire physique, budgets et suivi, prévision de trésorerie, consolidation de gestion | Livré |

Services : `ledgers` (`open_ledger`, `checks`, `activate`), `accounts` (`create`, `update`, `set_status`, `check_postable`),
`chart_import`, `journals`, `periods` (`set_first_year`, `add_next_year`, `open_due`, `checks`, `close`,
`request_reopening`, `confirm_reopening`), `entries` (`create`, `update`, `remove`, `attach`, `submit`, `send_back`,
`validate`, `validate_many`, `correct`, `reverse_due`, `verify_chains`), `chain` (empreintes), `third_parties`,
`departments`, `reports` (`balance`, `ledger_lines`, `rows_of`, `visible`), `integration` (traduit les événements), `kinds` (cas et règles proposées),
`rules` (`propose`, `create`, `save`, `test`, `publish`), `posting` (calcule l'écriture), `documents` (`receive`, `replay`, `discard`,
`group_due`, `catch_up`, `control`), `closing_checks`, `matchings` (`match`, `run`, `undo`, `proposals`, `waiting`, `aging`),
`opening` (`run`, `situation`), `families` (natures), `expenses` (`create`, `submit`, `approve`, `refuse`, `cancel`),
`payments` (`payables`, `create`, `submit`, `execute`, `take_file`, `confirm`, `reverse`),
`statement_tables` (`propose`, `load`, `publish`, `uncovered`), `statements` (`compute`, `show`), `editions` (PDF), `seals` (`checks`, `request`, `confirm`, `cancel`, `deadline`, `remind`, `broken`),
`bank_files` (lit un CSV), `treasury` (`overview`, `import_statement`, `point`, `proposals`, `undo`, `state`, `close`, `watch`), `bank_entries` (`create`, `settle`), `tax_returns` (`prepare`, `figures`, `close`), `analytics` (`run`, `situation`, `reclassify`, `undo`, `before_correction`), `hotel_results` (`show`), `exports` (`run`, `keep`, `later`), `inventory` (`propose`, `write`, `write_conversion`, `mark`), `closing` (`checks`, `review`, `request`, `confirm`, `cancel`, `appropriate`), `openings` (`show`, `freeze`), `cash_flows` (`compute`), `year_notes` (`compute`, `write`), `assets` (`create`, `put_in_service`, `replan`, `run`, `cancel_run`, `dispose`, `schedule`), `asset_register` (`candidates`, `gaps`, `rows`, inventaire), `asset_import` (`run`), `budgets` (`create`, `save_lines`, `approve`, `followup`, `hint`, `watch`), `forecasts` (`show`, `save_schedule`), `consolidations` (`save`, `show`, `proposals`, `eliminate`, `link`, `workbook`). Socle : `taxes.issued`, `cash.tills`, `money.average`. Achats : `booked`, `settlement` et `commitments.open_orders`. PMS : `reservations.expected_income`. CORE : `services/books.py` garde la date de fermeture, lue par le Socle.
Permissions : `ledger.manage`, `account.view/create/edit/archive`, `journal.manage`, `period.view/close/reopen/seal`,
`journal_entry.view/create/edit/validate/correct`, `third_party.view/manage/match/unmatch`, `accounting_report.view/export`,
`posting_rule.view/edit/publish`, `source_document.replay/discard`, `expense_invoice.view/create/approve`,
`payment_order.view/create/approve/execute`, `bank_statement.manage`, `tax_return.manage`, `analytic_entry.manage`, `management_report.view`, `fiscal_year.close`, `fixed_asset.view/edit/dispose`, `budget.view/edit/approve`, `cash_forecast.view/edit`, `consolidation.view/manage`. Approbation : type `payment_order`. Numérotation : `payment_order`, `fixed_asset`.
Paramètres : `accounting.self_validation_limit`, `accounting.attachment_threshold`, `accounting.draft_alert_days`,
`accounting.settlement_tolerance`, `accounting.expense_approval_threshold`, `accounting.bank_auto_match`,
`accounting.budget_alert`, `accounting.cash_floor`.
Événements : `accounting.fiscal_year_closed`, `accounting.period_closed`, `accounting.period_reopened`, `accounting.entry_validated`, `accounting.document_rejected`, `accounting.supplier_invoice_paid`, `accounting.supplier_payment_reversed`. En direct : `accounting.changed`.
Notifications : `fiscal_year.closing`, `accounting_period.reopening`, `journal_entry.to_validate`, `journal_entry.sent_back`,
`accounting.chain_broken`, `source_document.anomaly`, `source_document.late`, `expense_invoice.to_approve/approved/refused`, `cash_account.negative`, `accounting.budget_overrun`. Tâches : `watch_budgets` (chaque nuit), `open_months` et `group_documents` (chaque heure),
`verify_chains` et `check_documents` (chaque nuit), `catch_up_documents` (à l'activation).
Reçoit : factures, avoirs, paiements, affectations, remboursements, mouvements et sessions de caisse, charges de folio, commissions,
réceptions, retours, factures et avoirs fournisseurs, mouvements de stock (version 2).
Écrans : `/factures-frais`, `/factures-frais/:id`, `/reglements`, `/reglements/:id`, `/pieces-comptables`, `/regles-imputation`, `/ecritures`, `/balance`, `/grand-livre/:id`, `/balance-agee`, `/lettrage`, `/tiers`, `/services-comptables`, `/comptabilite`,
`/plan-comptable`, `/journaux-comptables`, `/exercices`, `/cloture-annuelle`, `/etats-financiers`, `/rapprochement-bancaire`, `/rapprochement-bancaire/:id`, `/declarations-taxe`, `/declarations-taxe/:id`, `/resultat-hotel`, `/analytique`, `/exports-comptables`,
`/immobilisations`, `/immobilisations/:id`, `/immobilisations/inventaire`, `/immobilisations/etiquettes`, `/budgets`, `/budgets/:id`, `/prevision-tresorerie`, `/consolidation`, `/consolidation/:id`.

## Maintenance (`apps/maintenance`) — MT-L1 à MT-L5 livrés

| Lot | Contenu | État |
|---|---|---|
| MT-L1 | Lieux, équipements et étiquettes, demandes d'intervention, ordres de travail, planning, tableau technique | Livré |
| MT-L2 | Téléphone du technicien (`/mes-ordres`) : temps, photos, travail sans réseau | Livré |
| MT-L3 | Blocage des chambres, signalements de l'hébergement | Livré |
| MT-L4 | Plans d'entretien, contrôles obligatoires, contrats, alertes d'échéance | Livré |
| MT-L5 | Pièces du stock, demandes aux Achats, prestataires, coûts, indicateurs | Livré |

Dépendances facultatives : `pms` (chambres), `purchasing` (fournisseurs), `accounting` (immobilisations), `inventory`.
Services : `lists` (familles, équipes, techniciens), `locations` (arbre, `follow_rooms`, `on_room`), `equipment` (fiche, déplacement,
état, relevés, historique), `requests` (`create`, `similar`, `join`, `assign`, `reject`, `reopen`, `warn_late`), `orders` (`create`, `update`,
`plan`, `start`, `pause`, `finish`, `check`, `close`, `cancel`, temps, points, photos), `gestures` (`receive` : geste du téléphone, une seule fois).
`plans` (`create`, `update`, `archive`, `skip`, `run`, `load`), `inspections` (contrôles, `report`, `run`), `contracts`, `deadlines` (`upcoming`,
`warn`) : décision 0083.
`parts` (`take`, `set_used`, `ask`, `on_goods`), `costs` (`of`, `settled` à la clôture, `add_expense`, `remove_expense`), `slips` (bon du
prestataire), `reports` (`of_period`) : décision 0084.
Site : `features/maintenance/field/` garde les ordres et les gestes sur le téléphone, puis les envoie (décision 0081).
Permissions : `maintenance_request.view/create`, `work_order.view/create/plan/execute/check/close/block_room`, `equipment.view/edit`,
`maintenance_plan.manage`, `maintenance_contract.view/edit`, `maintenance_report.view`, `maintenance_config.manage`. Numérotations : `maintenance_request`, `work_order`, `equipment`.
Paramètres : `maintenance.urgent_minutes`, `maintenance.high_hours`, `maintenance.normal_days`, `maintenance.check_before_close`,
`maintenance.self_check`, `maintenance.plan_lead_days` (14), `maintenance.alert_first_days`, `alert_second_days`, `alert_last_days` (60, 30, 7),
`maintenance.hourly_rate` (établissement, vide par défaut).
Événements : `maintenance.request_created`, `maintenance.request_resolved`, `maintenance.work_order_closed`, `maintenance.inspection_overdue`. Reçoit : `room.saved`
et `room.issue_reported` (publiés par le PMS), `purchasing.goods_received`. Notifications : `maintenance.request_*`, `maintenance.order_*`, `maintenance.room_*`,
`maintenance.deadline_*`.
Tâches, toutes les 5 minutes : `warn_late_requests`, `follow_room_blocks`. Toutes les heures : `prepare_work`, `warn_deadlines`.
Service appelé dans le PMS : `rooms.hold`, `rooms.free`, `rooms.situation`, `rooms.free_days` ; `housekeeping.unfollowed`, `follow`, `settled` (décision 0082).
Dans le Stock : `movements.issue`, `movements.give_back`. Dans les Achats : `requests.create`, `submit`, `departments`, `statuses`, `served` ;
`charges.listing`, `charges.locked` (coût net d'une facture).
Écrans : `/tableau-technique`, `/mes-ordres`, `/mes-ordres/:id`, `/signaler-une-panne`, `/demandes-intervention`, `/demandes-intervention/:id`, `/ordres-de-travail`,
`/ordres-de-travail/:id`, `/planning-technique`, `/equipements`, `/equipements/:id`, `/equipements/etiquettes`, `/equipements/scan`,
`/plans-entretien`, `/plans-entretien/:id`, `/controles`, `/couts-maintenance`, `/reglages-maintenance`.

## Événements (`apps/events`) — EV-L1 à EV-L6 livrés

| Lot | Contenu | État |
|---|---|---|
| EV-L1 | Espaces et réunions d'espaces, matériel, dossiers, options, calendrier | Livré |
| EV-L2 | Prestations, forfaits, conditions, devis, versions, remises, accord du client, contrat | Livré |
| EV-L3 | Acomptes, confirmation, nombre garanti, annulation avec pénalité, compte et facture finale | Livré |
| EV-L4 | Fiche d'exécution par équipe, versions et lectures, équipes, jour J | Livré |
| EV-L5 | Contingent de chambres demandé à l'hôtel, prix négocié, date de libération | Livré |
| EV-L6 | Consommations du point de vente, bilan, rapports | Livré |

Dépendances facultatives : `pms` (contingent de chambres ; sans lui, l'hébergement reste au devis), `pos` (consommations ; sans lui, elles s'ajoutent à la main en suppléments). Proposé aux centres événementiels et aux hôtels.
Services : `spaces` (espaces, réunions, capacités, prix, photos, plan, matériel), `occupancy` (`hold`, `release`, `promote`, `peak`, `nearest`),
`slots` (créneaux, `block`, `unblock`, `availability`, `between`), `options` (`take`, `extend`, `release`, `release_due`, `warn`),
`bookings` (`create`, `update`, `lose`, `reopen`) : décision 0085. `offers` (prestations, forfaits, conditions), `quotes` (`create`, `save`,
`revise`, `ask_approval`, `send`, `accept`, `refuse`, `margin`), `quote_documents` (PDF du devis et du contrat, e-mails) : décision 0086. `deposits` (`plan`, `states`, `missing`, `upcoming`, `remind`,
`warn`), `outcome` (`confirm`, `guarantee`, `penalty`, `cancel`, `finish`), `account` (`view`, suppléments, `invoice`, `reopen`) : décision 0087.
`sheets` (équipes, `create`, `save`, `publish`, `acknowledge`, `mark`, `stale`, `forget_allergies`), `sheet_documents` (PDF d'une équipe),
`running` (`board`, `start`, `extend`, `consume`) : décision 0088. `lodging` (`view`, `save`, `ask`, `release`) : décision 0089.
`tabs` (`save`, `listed`, `situation`, `charge`, `cancel`, `take`, `give_back`, `priced_lines` : appelé par le point de vente), `review` (bilan, figé à la facture),
`reports` (`of_period`, `workbook`) : décision 0090.
Origines dans le Socle : `event_booking` (acompte), `event_penalty` et `event_invoice` (factures).
Permissions : `event.view/create/edit/confirm/cancel/override/bill`, `event_space.manage`, `event_quote.create/send/discount/view_margin`, `event_config.manage`,
`event_sheet.view/edit/execute`, `event_report.view`.
Numérotation : `event_booking` ; un devis porte le numéro du dossier et sa version. Paramètres : `events.option_days` (7),
`events.quote_days` (15), `events.guaranteed_days` (7), `events.decrease_percent` (0), `events.allergy_days` (30), `events.tab_warning_percent` (80). Circuit d'approbation : `event_discount` (remise, ou baisse d'un événement confirmé).
Événements : `events.booking_confirmed`, `events.booking_cancelled`, `events.booking_closed`, `events.sheet_published`. Reçoit : `payment.validated`, `payment.reversed`,
ses propres `events.booking_confirmed` et `events.booking_cancelled` (contingent), `reservation_group.released`.
Notifications : `events.option_ending`, `events.option_released`, `events.option_promoted`,
`events.quote_expired`, `events.quote_not_sent`, `events.deposit_paid`, `events.deposit_reversed`, `events.deposit_late`,
`events.reminder_not_sent`, `events.sheet_published`, `events.sheet_outdated`, `events.sheet_cancelled`, `events.lodging_short`, `events.lodging_released`. Tâches : `follow_options` chaque minute, `follow_quotes` (échéances et envois à reprendre), `follow_deposits`
(acomptes en retard, relances à reprendre), `forget_allergies` (chaque jour).
Fiches clients : le module suit les fusions, et refuse d'anonymiser un client dont un dossier est ouvert. Une option, un événement
vendu ou un acompte non imputé empêche la désactivation du module.
Écrans : `/banquets` (calendrier), `/banquets/dossiers`, `/banquets/dossiers/nouveau`, `/banquets/dossiers/:id`, `/banquets/dossiers/:id/compte`,
`/banquets/dossiers/:id/chambres`, `/banquets/dossiers/:id/consommations`, `/banquets/dossiers/:id/bilan`, `/banquets/echeances`, `/banquets/devis/:id`, `/banquets/fiches`, `/banquets/fiches/:id`, `/banquets/jour-j`, `/banquets/equipes`,
`/banquets/espaces`, `/banquets/offres`, `/banquets/rapports`.

## Blanchisserie (`apps/laundry`) — BL-L1 à BL-L4 livrés

| Lot | Contenu | État |
|---|---|---|
| BL-L1 | Types, dotations, états, mouvements, sorties, inventaire du linge | Livré |
| BL-L2 | Lots internes et sous-traités, retours, pertes, bon PDF, facture du prestataire | Livré |
| BL-L3 | Tickets des clients, tarif, note de chambre ou facture du Socle, réclamations | Livré |
| BL-L4 | Linge neuf du Stock, demandes d'achat, produits de lavage, linge des chambres, uniformes, rapport | Livré |

Dépendances facultatives : `pms` (nombre de chambres des dotations ; sans lui, il se saisit ; charges sur la chambre, objets trouvés), `purchasing` (fiche et factures du
prestataire de lavage, demandes d'achat) et `inventory` (linge neuf, produits de lavage).
Proposé aux hôtels. Services : `types` (`create`, `update`, `set_archived`, `Needs` : besoin), `places`, `movements` (`move`, `reverse`, `write`),
`discards` (`request`, `approve`, `refuse`), `counts` (`open_count`, `save_lines`, `submit`, `reopen`, `approve`, `cancel`), `board` (`of`) : décision 0091 ;
`batches` (`create`, `update`, `send`, `receive`, `settle`, `close`, `cancel`, `warn_late`, `watch`), `billing` (`of`, `match`, `unmatch`), `slips` : décision 0092 ;
`articles` (`create`, `update`, `set_archived`), `tickets` (`preview`, `create`, `update`, `confirm`, `set_promise`, `bill`, `correct`, `start`, `ready`,
`hand_over`, `set_leaving`, `cancel`, `give_up`, `warn_unclaimed`, `on_departure`), `claims` (`declare`, `decide`) : décision 0093 ;
`stock` (`choices`, `issue`, `give_back`), `restock` (`watch`, `ask`, `asked`), `programs` (`create`, `update`, `set_archived`, `consume`),
`cleaning` (`on_finished`), `uniforms` (`issue`, `give_back`, `swap`, `lose`, `outstanding`), `reports` (`of`) : décision 0094.
Événements : écoute `stay.closed` et `housekeeping.finished` (publié par le PMS à la fin d'un ménage) ; publie `laundry.batch_closed`, `laundry.linen_shortage`, `laundry.ticket_ready` et `laundry.ticket_handed_over`.
Permissions : `linen.view/move/count/discard/approve_count`, `laundry_batch.manage/bill`, `laundry_ticket.view/create/hand_over/adjust`, `laundry_config.manage`. Rôle modèle : `linger`.
Paramètres : `laundry.linen_sets` (3), `laundry.approval_pieces` (0), `laundry.loss_alert_percent` (0), `laundry.cutoff_time` (09:00),
`laundry.express_percent` (50), `laundry.express_hours` (0), `laundry.prices_include_tax` (oui), `laundry.claim_cap` (0), `laundry.unclaimed_days` (30),
`laundry.auto_after_housekeeping` (non).
Numérotations : `laundry_batch` (LV-…), `laundry_ticket` (BL-…).
Notifications : `laundry.discard_waiting`, `laundry.count_ready`, `laundry.batch_late/missing/extra`, `laundry.ticket_claim/unclaimed/left`, `laundry.linen_shortage`. Tâche horaire : `warn_late_batches`.
Un inventaire ouvert, une sortie à approuver, un lot parti non clos ou un ticket non remis empêche la désactivation du module.
Écrans : `/linge` (tableau), `/linge/mouvements`, `/linge/lots`, `/linge/lots/:id`, `/linge/factures`, `/linge/inventaires`, `/linge/inventaires/:id` (téléphone), `/linge/tickets`, `/linge/tickets/:id`, `/linge/uniformes`, `/linge/rapports`, `/linge/tarif`, `/reglages-linge`.

## Ressources humaines (`apps/hr`) — HR-L1 à HR-L9 livrés, module complet

Services : `scope` (`employees`, `whole`, `assignments`, `departments` : **toute lecture d'un dossier passe par là**), `employees` (`search`, `create`,
`update`, `set_archived`, `set_photo`), `assignments` (`add`, `update`, `remove`, `current`, `pick`), `private` (`read`, `write`), `bank` (`propose`, `reveal`,
`decide`), `accounts` (`link`, `invite`, `feed`), `lists` (services et fonctions) : décision 0095.
`contracts` (`prepare`, `issues`, `sign`, `amend`, `suspend`, `terminate`, `covering`, `follow`), `papers` (pièces du dossier), `social` (règles validées), `templates`
(modèles), `deadlines` (`listing`, `warn`) : décision 0096. Tâche horaire : `follow_contracts`. Événement publié : `hr.employee_hired`.
`planning` (`prepare`, `add`, `edit`, `remove`, `fill`, `set_needs`, `needs`, `answer`), `planning_checks` (`review`), `publishing` (`publish`, `unseen`), `own`
(« Mon espace ») : décision 0097. Événement publié : `hr.schedule_published`.
`absences` (types, jours fériés, périodes fermées), `leave_counters` (`balances`, `adjust`, `accrue`, `follow_taken`), `leaves` (`ask`, `enter`, `approve`, `refuse`,
`offer`, `accept`, `cancel`, `withdraw`), `publishing.release` (créneaux libérés) : décision 0098. Événements publiés : `hr.absence_approved`, `hr.absence_cancelled`.
`clock` (tablettes, codes, `verify`, `punch`, `receive`), `attendance` (calcul d'une journée : `read`, `present`, `state` ; n'écrit rien), `timesheets` (`correct`, `as_planned`,
`decide`, `validate`, `dispute`, `maintain`, `warn`) : décision 0099. Tâche toutes les cinq minutes : `watch_attendance`. Routes publiques `hr/clock…`, par clé d'appareil.
`hours` (classement des heures validées : `of_week`, `Sorter`, `rates`, `settle` pour le repos à récupérer, `adopt` et `withdraw` d'une règle), `timesheets.mark_rest`, `social.Book` (règles lues une fois) : décision 0100.
`payroll` (`start`, `review`, `reopen`, `waive`, `content`, `close`, `pending`, `warn`), `payroll_entries` (rubriques ; `propose`, `decide`, `stop`, `cancel`), `payroll_locks` (`guard`, `closed`, `refuse_closed` : **toute écriture sur une feuille, une absence ou un avenant passe par là**), `payroll_export` (codes, `export`, `opened`, `expire`) : décision 0101. Événement publié : `hr.payroll_period_closed`. Une période en contrôle empêche la désactivation du module.
`trainings` (catalogue, exigences, séances, `certify`, `withdraw`, `matrix`), `items` (matériel remis, uniformes lus à la Blanchisserie), `journeys` (tâches types, `arrive`, `settle`, `remind`), `departures` (`preview`, `announce`, `change`, `cancel`, `complete`, `follow`), `leaving` (`refuse`, `check` : **toute fin de contrat ou affectation d'une personne qui part passe par là**) : décision 0102. Événements publiés : `hr.employee_departed`, `hr.certificate_expiring`. Un départ ouvert empêche la désactivation du module. Le CORE fournit `users.end_access` et `restore_access`.
`swaps` (`propose`, `accept`, `decline`, `withdraw`, `preview`, `approve`, `refuse`, `expire`), `publishing.revise` (nouvelle version publiée à partir de l'ancienne), `forecasts` (règles, `proposals`, `accept`), `tips` (règles, calcul, `enter`, `distribute`), `reports` (`Report`) : décision 0103. Événements publiés : `hr.shift_swapped`, `hr.tips_distributed`. Lit les autres modules par `pms/services/forecasts`, `pos/services/staffing` et `events/services/sheets.staff`, seulement s'ils sont actifs.
Permissions : `employee.view/view_all/create/edit/view_private/view_bank/edit_bank/approve_bank`, `hr_config.manage`, `employment_contract.view/create/sign/terminate/view_salary`, `shift.view/plan/publish/override`, `leave_request.approve`, `leave_balance.adjust`, `time_entry.create_manual`, `timesheet.validate`, `payroll_item.view/create/approve`, `payroll_period.close/export`, `training.view/manage`, `issued_item.manage`, `tip_pool.manage`, `hr_report.view`. « Mon espace » n'en demande aucune. Rôles modèles : `responsable_rh`, `chef_de_service`.
Notifications : `employee.bank_pending`, `employee.bank_asked`, `employee.bank_changed`, `employee.deadline_essai/terme/document`, `employee.schedule_published/changed/late`, `employee.loan_asked/loan_refused`, `employee.leave_asked/second/approved/refused/offered/cancelled/cancel_asked`, `employee.clock_elsewhere/refused/missing`, `employee.exit_missing(_own)`, `employee.hours_corrected`, `employee.rest_changed`, `employee.day_reopened`, `employee.dispute(_second/_corrected/_kept)`, `employee.sheets_waiting`, `employee.pay_asked/pay_refused`, `employee.payroll_ending`, `employee.deadline_certification`, `employee.tasks_arrivee/tasks_depart`, `employee.task_due`, `employee.swap_*`, `employee.tips_shared`.
Paramètres : `hr.alert_first_days` (60), `hr.alert_second_days` (30), `hr.alert_last_days` (7), `hr.late_change_hours` (48), `hr.leave_second_days` (5), `hr.leave_advance_days` (0), `hr.late_tolerance_minutes` (5), `hr.clock_photo` (non), `hr.payroll_file_days` (30).
Fonctionne sans aucun autre module actif. Écrans : `/salaries`, `/salaries/nouveau`, `/salaries/:id`, `/salaries/:id/contrat`, `/contrats-travail/:id`, `/echeances-rh`, `/reglages-rh`, `/mon-espace`, `/planning-equipe`, `/horaires-types`, `/absences`, `/compteurs-conges`, `/presences`, `/feuilles-de-temps`, `/primes-retenues`, `/periode-paie`, `/formations`, `/arrivees-departs`, `/arrivees-departs/:id`, `/pourboires`, `/rapports-rh`, et `/pointage` (tablette, hors session).

## Relation client (`apps/crm`) — CRM-L1 à CRM-L9 livrés

Services : `contacts` (`digest`, `masked`, `family`, `reachable`), `texts` (`create`, `publish`, `withdraw`, `presented`, `for_client`), `consents` (`record`, `withdraw`, `overview`,
`questions`, `to_ask`, `skip`, et **`can_contact` : tout envoi commercial passe par là**), `links` (centre de préférences), `arrival` (questions posées par le PMS), `imports` : décision 0104.
Facultatifs : PMS, point de vente, événements, maintenance. Le PMS lui demande ses questions par `CONSENT_SOURCES`, dans `pre_registration` et `registration` ; module inactif, il ne reçoit rien.
Suit la vie des fiches du Socle par `MERGE_HANDLERS` et `ANONYMISATION_HANDLERS`. Événement publié : `crm.consent_changed` (sans contact).
Historique : `history` (`sync`, `rebuild`) redemande chaque objet au `services/history.py` du PMS, du point de vente, des événements et du Socle ; `measures` (mesures gardées, montants à la demande) ; `profiles` (liste, fiche, fil, résumé) : décision 0105.
Connaissance : `tastes` (catalogue et préférences), `birthdays`, `notes`, `requests` (demandes du client), `dossier` (fichier d'accès) : décision 0106. Le PMS propose préférences et anniversaire au client par `WISH_SOURCES`, dans `pre_registration`.
Réclamations : `complaints` (`create`, `assign`, `reply`, `resolve`, `escalate`, `reopen`, `close`, gestes, `repair`, `follow`) et `dashboard` : décision 0107. Événements publiés : `crm.complaint_opened/escalated/closed`. Lit `maintenance.request_resolved` ; approbation `complaint_gesture`. Une réclamation en cours empêche la désactivation du module.
Segments : `criteria` (critères fermés : `read`, `matching`, `explain`) et `segments` (`preview`, `create`, `update`, `activate`, `recount`, `freeze`, `archive`, `export`, `why`) : décision 0108. Ajouter un critère : une ligne dans `criteria.CRITERIA` et ses textes `segments.criteria/say/why`.
Campagnes : `senders` (domaine d'envoi), `templates`, `letters` (blocs, champs, rendu), `campaigns` (`create`, `submit`, `pause`, `resume`, `stop`, `copy`, `report`), `audiences` (décompte et contrôles), `sendings` (file d'envoi), `returns` (retours du prestataire) : décision 0109. Approbation `campaign`, comptée en destinataires. Le PMS garde `campaign_code` sur la réservation.
SMS et automatismes : `texting` (expéditeur, STOP, estimation), `automations` (déclencheurs, `fill`), `core/services/sms.py` (comptage, prestataires). Satisfaction : `surveys` (questionnaire, réponse sans compte, résultats, affiche) et `reviews` (avis publics, import) : décision 0110.
Fidélité : `loyalty_program` (versions, `publish`, `end`, `join`, `leave`, `simulate`), `loyalty` (`enrol`, `write` : **seul chemin vers le grand livre**, `climb`, `adjust`, `set_status`, `follow`) et `earnings` (`sync` : écart d'une facture) : décision 0111. Lit `invoice.issued`, `credit_note.issued`, `payment.validated/allocated/reversed`, `stay.closed` ; publie `crm.loyalty_level_changed` et `crm.points_expired` ; approbation `loyalty_adjustment`, comptée en points. Participer au programme empêche la désactivation du module.
Utilisation des points : `redemption` (`offer`, `hold`, `send_code`, `verify`, `confirm`, `release`, `consume`, `expire`), appuyé sur `pos/services/loyalty` et `pms/services/loyalty` (écrire et retirer la remise) ; `liability` (valeur restante, mois arrêtés) et `reports` : décision 0112. S'inscrit dans `invoices.LOYALTY_HANDLERS` et `DROPPED`. Publie `crm.points_liability_calculated`.
Tâches : `follow_loyalty` (chaque heure ; réservations échues et mois finis à toute heure, le reste en journée), `follow_campaigns` (chaque minute ; elle envoie aussi les messages automatiques), `follow_senders` (chaque heure), `follow_segments` (chaque nuit), `follow_complaints` (chaque minute), `follow_measures` et `follow_knowledge` (chaque heure), `rebuild_history` (à l'activation et depuis les réglages).
Permissions : `contact_consent.view/create`, `customer_profile.view_summary/view/view_amounts/export`, `customer_preference.edit`, `customer_note.create/view_restricted/hide`, `complaint.view/create/handle/close/direct`, `complaint_gesture.approve`, `segment.view/create/export`, `campaign.view/create/approve`, `campaign_template.manage`, `guest_review.view/manage`, `loyalty_account.view/create/redeem/adjust/approve`, `loyalty_program.manage`, `loyalty_value.view`, `crm_report.view`, `crm_config.manage`. Rôles modèles : `responsable_relation_client`, `charge_marketing`.
Paramètres : `crm.consent_renewal_months` (36), `crm.note_retention_months` (36), `crm.complaint_*` (délais par priorité, 9.5), `crm.gesture_approval_from` (0 : toujours un accord), `crm.impact_assessment_done` (non : aucun segment ne s'active), `crm.solicitation_max` (2) par `crm.solicitation_days` (30), `crm.sending_from_hour` et `crm.sending_to_hour` (8 à 20), `crm.campaign_approval_over` (200), `crm.sms_sender`, `crm.sms_stop_number`, `crm.sms_price` (0 : inconnu). Notifications : `consent.many`, `guest.birthday`, `data_request.received`, `data_request.due`, `complaint.*`, `segment.exported`, `campaign.*`, `review.low`. Routes publiques : `crm/public/preferences/<jeton>`, `crm/public/unsubscribe/<jeton>`, `crm/public/clicks/…`, `crm/public/surveys/<jeton>`, `crm/webhooks/messaging/generique` (signée).
Écrans : `/relation-client` (tableau de bord), `/reclamations`, `/reclamations/nouvelle`, `/reclamations/:id`, `/historique-clients`, `/historique-clients/:id`, `/segments`, `/segments/nouveau`, `/segments/:id`, `/segments/:id/modifier`, `/campagnes`, `/campagnes/nouvelle`, `/campagnes/:id`, `/campagnes/:id/modifier`, `/modeles-messages`, `/modeles-messages/:id`, `/messages-automatiques` (et `/nouveau`, `/:id`, `/:id/modifier`), `/fidelite`, `/fidelite/:id`, `/programme-fidelite`, `/rapports-crm`, `/valeur-points`, `/avis`, `/questionnaires`, `/questionnaires/:id`, `/accords` (journal, opposition), `/demandes-donnees`, `/reglages-crm` (textes, adresse d'envoi, catalogue des préférences, reprise, relecture de l'historique), `/mes-preferences/:token` et `/questionnaire/:token` (client, hors session), deux blocs (accords, à savoir) sur la fiche client et la réservation, et un résumé du client sur la fiche, la réservation, la réservation de table et l'événement.

## Modules métier déclarés (pas encore développés)

Aucun aujourd'hui. Un module annoncé avant d'être livré se déclare dans `_BUILT_IN`, dans `apps/core/catalogue.py`.

Un module livré comme application Django fournit son propre `manifest.py`, lu au démarrage
(décision 0005) ; sa déclaration provisoire dans le catalogue est alors à retirer.

## Ajouter un module (procédure)

Pour lire des événements métier : déclarer `subscriptions=(Subscription(...),)` dans le
manifeste, avec une fonction idempotente par l'identifiant de l'événement.


1. Créer `apps/<code>/` (models, services, views, urls, manifest, migrations, tests) et
   l'ajouter à `INSTALLED_APPS`.
2. Monter les routes sous `api/v1/<code>/` dans `config/urls.py` ; chaque vue déclare
   `module = "<code>"` et `required` avec des permissions de ce module.
3. Tables clientes : `TenantModel`, contrainte `(organisation, id)`, migration d'isolation
   (`sql.isolation`, `sql.composite`).
4. Inscrire chaque route dans `apps/core/tests/test_cross_access.py`.
5. Traductions dans `frontend/src/i18n/fr.json`, écrans dans `frontend/src/features/<code>/`.
