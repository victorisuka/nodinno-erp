# Décisions architecturales

Registre des décisions importantes. Le détail de chaque décision, avec ses justifications et
ses « reste à faire », est dans [`decisions/`](decisions/) : ces fichiers font foi et ne sont
pas réécrits ; une nouvelle décision prend le numéro suivant (`0011-…md`) et s'ajoute ici.

Spécifications de référence : [`specs/`](specs/) (cahier des charges, CORE, Socle partagé).
Les règles citées (RG-…, D…, S…, A…) renvoient à ces documents.

## Index

| N° | Sujet | Décisions principales |
|---|---|---|
| [0001](decisions/0001-fondations.md) | Fondations (phase 0) | Python 3.15, Django 6.1, PostgreSQL 19, Redis 8, Node 26 ; modèle `core.User` dès le départ ; rôle applicatif sans `BYPASSRLS` ; TypeScript 5.x (contrainte `openapi-typescript`) ; `AUTOBAHN_USE_NVX=0` |
| [0002](decisions/0002-tenant-et-isolation.md) | Tenant et isolation (lot 1) | Décisions D1 à D10 des spécifications CORE ; règles pour toute table cliente (`TenantModel`, RLS forcée, clés composées) et toute route cliente (`TenantAPIView`, test d'accès croisé) |
| [0003](decisions/0003-identite.md) | Identité (lot 2) | Tables d'identité sous RLS, lecture par valeur exacte avant connexion ; empreintes seules pour jetons et codes ; secret TOTP chiffré ; une invitation ne change jamais un mot de passe existant |
| [0004](decisions/0004-droits.md) | Droits (lot 3) | Catalogue des permissions dans le code, pas en base ; rôle Administrateur verrouillé avec tout le catalogue ; version des droits = UUID ; on n'agit que sur des droits qu'on détient soi-même (anti-élévation) |
| [0005](decisions/0005-etablissements-modules.md) | Établissements et modules (lot 4) | Manifestes de modules ; module fictif `demo` ; ordre des contrôles d'accès ; droit détenu vs droit effectif ; activation synchrone ; désactivation en deux temps ; fin de souscription calculée |
| [0006](decisions/0006-parametres-temps-reel.md) | Paramètres et temps réel (lot 5) | Paramètres à niveaux avec verrou, règles de sécurité qui se durcissent seulement ; numérotation transactionnelle sans trou ; notifications par code ; WebSocket sans données ; table d'envoi |
| [0007](decisions/0007-console-recette.md) | Console et recette (lot 6) | Console séparée `/api/v1/platform/`, drapeau `app.platform` limité ; double audit ; accès support accordé par le client ; recette 15.2 ; sessions suivies et révocables, délai d'inactivité par organisation |
| [0008](decisions/0008-socle-clients.md) | Socle : A1 à A7 et clients (L1) | Codes en anglais ; socle actif avec le premier module qui facture ; numéro client `C000001` ; téléphones E.164 ; recherche sans accents ; données sensibles chiffrées et auditées ; anonymisation irréversible |
| [0009](decisions/0009-socle-taxes-devises.md) | Socle : devises et taxes (L2) | Profil RDC (USD, CDF, TVA 16 %) ; `Decimal` partout ; arrondi par devise et par ligne de taxe ; jamais de taux de change inventé ; taux datés sans chevauchement ; service de calcul unique |
| [0010](decisions/0010-socle-factures.md) | Socle : factures (L3) | Émission en une transaction ; facture émise immuable (service + déclencheurs SQL) ; antidatage encadré ; remises au-delà du plafond approuvées par une autre personne ; PDF unique et chiffré ; modèles versionnés ; certification prévue, non branchée |
| [0011](decisions/0011-socle-encaissements.md) | Socle : encaissements (L4) | Moyens par établissement et par devise ; encaissement jamais supprimé ni modifié ; clé d'idempotence obligatoire ; affectations plafonnées par la base ; acomptes et compte client ; reçu PDF ; espèces refusées jusqu'aux caisses (L6) |
| [0012](decisions/0012-socle-avoirs-remboursements.md) | Socle : avoirs et remboursements (L5) | Avoir aux montants et taux d'origine, plafonné par la base ; excédent payé libéré en crédit par des affectations négatives ; contrepassation le jour même ou chèque impayé ; remboursement de la seule part libre, approbation d'un autre responsable au-delà du seuil |
| [0013](decisions/0013-socle-caisses-bons.md) | Socle : caisses et bons cadeaux (L6) | Session par caissier et par caisse garantie par la base ; mouvements signés en ajout seul ; comptage à l'aveugle, écart motivé, validation par un autre ; espèces liées à la session du caissier, rendu dans une autre devise ; bon = passif, solde recalculé et plafonné par la base |
| [0014](decisions/0014-socle-evenements-fusion-rapprochement.md) | Socle : événements, fusion, rapprochement, certification (L7) | Événements métier dans le CORE, publiés dans la transaction, livrés jusqu'à accusé ; fusion champ par champ, pièces reportées vers la seule fiche de fusion ; relevés CSV pointés par référence et montant, écarts visibles ; certification avant envoi, désactivée par défaut |
| [0015](decisions/0015-socle-facture-partagee.md) | Socle : facture partagée (complément de L3) | Groupe de facturation ; répartition par lignes ou par pourcentage émise en une transaction ; somme des parts exacte au centime, reste à la dernière part ; origine portée par le groupe |
| [0016](decisions/0016-pms-decisions-parc.md) | PMS : décisions B1 à B9 et parc (P-L1) | Codes anglais, `reservation.delete` limité aux options, date d'exploitation tenue par le PMS, facture du folio sans recalcul, acomptes de folio ; types et chambres archivés jamais supprimés, type daté sans chevauchement, mise hors service bloquée par les conflits |
| [0017](decisions/0017-pms-tarifs.md) | PMS : tarifs et calcul du prix (P-L2) | Prix par plan, type, saison et jour, le plus spécifique l'emporte ; un nouveau prix clôt l'ancien, chevauchements refusés par la base ; suppléments par âge ; restrictions signalées ; calcul unique avec les taxes du Socle, jamais de prix inventé |
| [0018](decisions/0018-pms-reservations.md) | PMS : disponibilité et réservations (P-L3) | Disponibilité calculée ; type verrouillé et recompté, chambre protégée par la base ; prix et règles copiés ; dérogation et sur-réservation sur permission ; pénalité facturée par le Socle |
| [0019](decisions/0019-retrait-module-demo.md) | Retrait du module fictif `demo` | Tests du CORE portés sur le PMS ; le PMS bloque sa désactivation tant que des réservations sont en cours ; migration de nettoyage des bases existantes |
| [0020](decisions/0020-pms-planning.md) | PMS : planning graphique (P-L4) | Chambres en lignes, nuits en colonnes, libres par type ; glisser-déposer = modification (mêmes contrôles, prix recalculé) ; clavier ; chargé en quelques requêtes |
| [0021](decisions/0021-pms-sejour.md) | PMS : séjour (P-L5) | Séjour avec historique des chambres protégé par la base ; arrivée le jour prévu, chambre libre et non occupée, identité exigée ; surclassement offert ou facturé ; départ qui retire les nuits non consommées ; listes du jour |
| [0022](decisions/0022-pms-folio.md) | PMS : folio et facture (P-L6) | Charges immuables (base) ; folios par payeur, routage, transferts par paires ; facture précalculée du Socle ; départ soldé ou non soldé autorisé |
| [0023](decisions/0023-pms-menage.md) | PMS : ménage (P-L7) | Propreté tracée par un seul service ; contrôle de la gouvernante paramétrable ; liste du jour ordonnée et répartie ; ne pas déranger ; signalement autonome, bloquant avec permission ; le ménage ne voit pas les données du client |
| [0024](decisions/0024-pms-cloture.md) | PMS : clôture et rapports (P-L8) | Date d'exploitation avancée par la clôture ; contrôles bloquants ; clôture atomique, journée figée en base ; indicateurs lus sur les rapports figés ; rappel d'une clôture oubliée |
| [0025](decisions/0025-pms-agences-groupes.md) | PMS : agences, sociétés, groupes, attente (P-L9) | Commission sur le prix facturé net des avoirs, figée une fois payée ; plafond de crédit avec accord motivé ; groupe réservé d'un bloc ; alerte à chaque libération |
| [0026](decisions/0026-pms-vigilance-objets-preenregistrement.md) | PMS : vigilance, objets trouvés, pré-enregistrement (P-L10) | Jamais de refus d'office, décision tracée, motif protégé ; page publique par jeton, saisie chiffrée puis effacée ; le PMS suit les fusions de clients |
| [0027](decisions/0027-pms-confirmation.md) | PMS : confirmation en PDF et par e-mail | Contenu figé et comparé à la réservation ; envoi suivi et rejoué ; prix masqués à l'occupant d'un groupe payé par son responsable ; textes échappés dans tous les PDF |
| [0028](decisions/0028-socle-relances.md) | Socle : relances des factures échues | Préparées par le logiciel, envoyées par une personne ; trois niveaux, suspension avec motif ; envoi suivi partagé dans le CORE |
| [0029](decisions/0029-pms-consignes-sante.md) | PMS : consignes de santé des clients | Détail chiffré, lecture journalisée ; consigne pratique visible du personnel sans la raison ; accord du client et effacement réel |
| [0030](decisions/0030-anonymisation-complete.md) | Anonymisation : copies de l'identité | Confirmations, relances, pré-enregistrements et fiches fusionnées effacés, fichiers compris ; pièces fiscales conservées |
| [0031](decisions/0031-pms-fiche-enregistrement.md) | PMS : fiche d'enregistrement à signer | A4 bilingue, produite à la demande et jamais conservée ; cases inconnues à remplir à la main ; conformité au formulaire de la RDC à valider |
| [0032](decisions/0032-pms-ajout-chambres-groupe.md) | PMS : ajouter des chambres à un groupe | Toutes ou aucune ; source, option et facturation du groupe ; plafond contrôlé sur tout le groupe à venir |
| [0033](decisions/0033-systeme-visuel.md) | Système visuel et tableau de bord | Identité tirée du logo, navigation latérale, tableau de bord sur données réelles, format de date réglé enfin appliqué |
| [0034](decisions/0034-pms-envoi-auto-preenregistrement.md) | PMS : envoi automatique du pré-enregistrement | Désactivé par défaut ; délai réglé par l'hôtel ; un seul lien par client et par jour ; jamais la nuit ni à un client signalé ; échec affiché |
| [0035](decisions/0035-pms-confirmation-groupe.md) | PMS : confirmation de groupe | Un seul document et un seul message au responsable ; chambres identiques regroupées ; aucun occupant nommé |
| [0036](decisions/0036-documents-anglais.md) | Documents en anglais | Langue du client, à défaut celle de l'hôtel ; confirmations entièrement en anglais ; factures, avoirs et reçus bilingues ; modèle français si aucun modèle anglais |
| [0037](decisions/0037-preenregistrement-relances-anglais.md) | Pré-enregistrement et relances en anglais | Le lien porte la langue, le client peut la changer ; lettre de relance entièrement en anglais ; interface du personnel en français |
| [0038](decisions/0038-socle-releve-compte.md) | Relevé de compte client | Par devise et par période, solde égal à celui du compte ; règlements pour un autre client ou dans une autre devise visibles ; rien n'est conservé |
| [0039](decisions/0039-socle-rapport-caisse.md) | Rapport de caisse | Comptage par coupure ; rapport PDF à signer, une fois la session fermée ; `cash.validate` suffit pour lire les sessions |
| [0040](decisions/0040-exports-tableur.md) | Exports vers un tableur | Classeurs .xlsx par période (factures, encaissements, caisses, exploitation), sans dépendance ni nouvelle permission, tracés dans l'audit |
| [0041](decisions/0041-envoi-releve.md) | Envoi du relevé de compte | Envoyé par une personne depuis la fiche client (`reminder.send`), document conservé, double envoi confirmé, suivi commun des e-mails |
| [0042](decisions/0042-bon-cadeau-pdf.md) | Bon cadeau en PDF | Page A5 à offrir, montant restant, noms et message imprimés sans être conservés, impression tracée |
| [0043](decisions/0043-rattacher-reservation-groupe.md) | Rattacher une réservation à un groupe | Rattacher ou retirer jusqu'à l'arrivée, prix et occupant inchangés, facturation du groupe, plafond contrôlé |
| [0044](decisions/0044-logo-documents.md) | Logo sur les documents | Un logo par établissement, imprimé sur tous ses documents, figé à l'émission d'une facture, image redessinée |
| [0045](decisions/0045-envoi-groupe-releves.md) | Envoi groupé des relevés | Clients qui doivent, cochés sauf déjà servis, envoi par une personne, refus sans effet sur les autres |
| [0046](decisions/0046-pos-specifications.md) | Point de vente : spécifications | Document du porteur repris ; adaptations C1 à C9 validées ; ajouts au Socle |
| [0047](decisions/0047-pos-carte.md) | Point de vente : carte et terminaux | Appareil associé par un code à usage unique ; « épuisé » expire avec la journée ; article sans prix invendable, sans taxe averti |
| [0048](decisions/0048-pos-commandes.md) | Point de vente : salle et commandes | Ajout idempotent sans version, correction avec version ; saisie gardée pendant une coupure ; prix et taxes copiés |
| [0049](decisions/0049-pos-preparation-pin.md) | Point de vente : envoi, préparation, annulations, code PIN | Un bon par poste, ligne envoyée figée, annulation écrite à côté avec motif et accord, code PIN limité à un terminal déclaré |
| [0050](decisions/0050-pos-additions.md) | Point de vente : addition, partage, encaissement, remboursement | Une part se règle d'un bloc par le Socle, ticket = facture en 80 mm, facture nominative par avoir et réémission, remboursement par le moyen d'origine |
| [0051](decisions/0051-pos-fin-de-service.md) | Point de vente : fin de service, pourboires, rapports | Pas de clôture avec une commande ouverte, transfert entre caisses ; pourboire à part du montant ; rapport copié à la validation |
| [0052](decisions/0052-pos-chambre.md) | Point de vente : chambre du client et repas compris | Charge au folio sans facture ni encaissement ; annulation tant que le folio n'est pas facturé ; un repas compris par personne et par jour |
| [0053](decisions/0053-pos-remises-menus-tables.md) | Point de vente : remises, offerts, menus, prix et tables | Plafond de remise par rôle, accord par PIN au-delà ; un menu vendu devient une ligne par étape ; fusion et déplacement avec avis en cuisine |
| [0054](decisions/0054-pos-emporter-chambre-reservations.md) | Point de vente : à emporter, en chambre, réservations de tables | Heures lues à l'horloge du lieu ; à emporter jamais mêlée aux autres ; table déjà prise = avertissement levé par un responsable ; installer ouvre la commande |
| [0055](decisions/0055-pos-hors-ligne.md) | Point de vente : mode hors ligne | Une vente faite est appliquée et signalée, un écart d'argent est bloqué ; facture au retour avec la référence du reçu provisoire ; espèces hors ligne interdites par défaut |
| [0056](decisions/0056-stock-et-recettes.md) | Stock et recettes | Le Stock ignore le restaurant ; une vente n'est jamais refusée par le stock, le manque est noté ; coût moyen par établissement ; mouvement figé, corrigé par un inverse |
| [0057](decisions/0057-inventaire-physique.md) | Stock : inventaire physique | Comptage à l'aveugle, dépôt verrouillé jusqu'à la clôture, ventes mises en attente, écarts validés par un responsable |
| [0058](decisions/0058-rapports-de-stock.md) | Stock : rapports | Lus dans les mouvements ; le coût moyen noté sur chacun garde aux jours passés leur valeur d'alors |
| [0059](decisions/0059-achats-specifications.md) | Achats : spécifications | Document du porteur repris ; adaptations D1 à D9 et ordre des lots validés |
| [0060](decisions/0060-fournisseurs-et-prix.md) | Achats : fournisseurs et prix | Fiche de l'organisation, ouverte par établissement ; compte bancaire validé par une autre personne ; prix datés sans chevauchement ; import simulé d'abord |
| [0061](decisions/0061-approbations-communes.md) | Approbations communes | Circuits du CORE par montant et par rôle ; jamais l'auteur ; déléguer prête un rôle et un plafond, pas la permission |
| [0062](decisions/0062-commandes-d-achat.md) | Commandes d'achat | Contenu en versions figées en base ; l'ancienne vaut jusqu'à l'accord ; taxes d'achat vides au départ ; « envoyée » quand le message est parti |
| [0063](decisions/0063-lots-et-peremption.md) | Lots datés et péremption | Suivi choisi article par article ; le premier à périmer sort d'abord, le périmé en dernier ; le stock d'avant est « sans date » ; date proche à confirmer |
| [0064](decisions/0064-receptions.md) | Réceptions | Rien en stock avant la validation, tout ou rien ensuite ; tolérances à zéro au départ, un responsable accepte tout surplus ; coût net, taxes non récupérables et frais compris ; une erreur se contrepasse |
| [0065](decisions/0065-achat-direct.md) | Achat direct | Commande, réception et caisse en un envoi, reçu obligatoire ; fermé tant que le plafond est à zéro ; accord après coup, un refus n'annule rien de lui-même ; l'annulation sort le stock et rend l'argent à la caisse encore ouverte |
| [0066](decisions/0066-suivi-et-rapports-d-achat.md) | Suivi et rapports d'achat | Retard dès le lendemain, acheteur prévenu une fois, relance préremplie ; achats lus dans les réceptions, contrepassation comptée à son jour ; ponctualité sur la première date, conformité en valeur ; prix comparés par unité de stock au taux de l'achat |
| [0067](decisions/0067-demandes-d-achat.md) | Demandes d'achat | Un droit simple, jamais sa propre demande ; quantité réduite sans effacer la demande ; une commande par fournisseur et dépôt, arrondi annoncé ; avancement calculé depuis les commandes et réceptions ; demande obligatoire en option |
| [0068](decisions/0068-factures-fournisseurs.md) | Factures fournisseurs | Comparées par ligne de commande, livraisons confondues ; ce qui n'est pas reçu ou pas commandé attend un avoir ; écart de prix accepté par une autre personne, dans son plafond ; bonne à payer, elle est figée ; règlement noté pour information ; achat direct hors facture |
| [0069](decisions/0069-retours-avoirs.md) | Retours et avoirs fournisseurs | Un retour part d'une réception et sort le stock au coût d'entrée ; seule la part déjà facturée attend un avoir ; un remplacement rouvre la commande ; un avoir ne compte qu'une fois contrôlé |
| [0070](decisions/0070-comptabilite.md) | Comptabilité : dossier, plan, journaux et périodes | Un dossier par société, plan importé du comptable et jamais inventé ; fermer dans l'ordre, rouvrir à deux ; la date de fermeture est déposée dans le CORE |
| [0071](decisions/0071-ecritures.md) | Comptabilité : écritures, tiers et états | Rien ne s'enregistre de déséquilibré ; une autre personne valide, numéro et empreinte à la validation ; une écriture validée ne se corrige que par son négatif ; les états séparent le brouillard |
| [0072](decisions/0072-pieces-et-regles-d-imputation.md) | Comptabilité : pièces, règles, anomalies | Les modules publient des événements complets ; une pièce par événement, une règle testée puis publiée par une autre personne ; sans règle, la pièce est en anomalie et bloque la fermeture du mois |
| [0073](decisions/0073-lettrage-balance-agee-et-reprise.md) | Comptabilité : lettrage, balance âgée, reprise | Lettrages équilibrés faits de parts de lignes, automatiques par la pièce ; écarts de change et de règlement comptés par règle publiée, seuil à 0 par défaut ; reprise en deux fichiers contrôlés, un brouillard validé par une autre personne |
| [0074](decisions/0074-achats-stock-frais-et-reglements.md) | Comptabilité : achats, stock, frais, règlements | Événements des achats et du stock complets (version 2) ; nature par famille d'articles ; facture de frais comptée à la soumission ; règlement compté à la confirmation, une facture dans un seul ordre ; écart de prix sans compte tant que le comptable n'a pas tranché | Acceptée |
| [0075](decisions/0075-etats-livres-et-cloture-informatique.md) | Comptabilité : états, livres, clôture | États calculés d'après une table versionnée, publiée à deux ; livres en PDF ; clôture à deux, irréversible, qui garde les livres et enchaîne les empreintes |
| [0076](decisions/0076-banque-et-taxes.md) | Comptabilité : banque et taxes | Relevés CSV aux colonnes choisies ; pointage toujours équilibré ; état arrêté à écart nul ; taux et base gardés par ligne de taxe ; déclarations préparatoires qui figent leurs lignes |
| [0077](decisions/0077-analytique-resultat-et-exports.md) | Comptabilité : analytique, résultat de l'hôtel, exports | Analytique à part, total nul par compte ; répartitions par clé, refaites si la base change ; résultat par service aux titres neutres ; exports tracés, colonnes choisies pour l'autre logiciel |
| [0078](decisions/0078-inventaire-cloture-annuelle-flux-notes.md) | Comptabilité : inventaire, clôture annuelle, flux et notes | À-nouveaux figés sans écriture, car les soldes se cumulent ; onze travaux d'inventaire en brouillard ; clôture à deux, définitive ; flux tirés des écritures, notes numérotées par Nodinno |
| [0079](decisions/0079-immobilisations-budgets-consolidation.md) | Comptabilité : immobilisations, budgets, prévision, consolidation | Amortissement linéaire au mois, fiches égales aux comptes pour clôturer ; budget approuvé à deux puis figé ; prévision sans écriture ; consolidation de gestion au taux moyen, éliminations confirmées |
| [0080](decisions/0080-maintenance-lieux-equipements-ordres.md) | Maintenance : lieux, équipements, demandes et ordres | Signaler et créer un ordre sont deux droits ; le technicien termine, le responsable contrôle et clôture ; chambres reprises de l'hébergement ; code QR vers le site ; ordre clos figé |
| [0081](decisions/0081-technicien-hors-ligne.md) | Maintenance : téléphone du technicien, hors ligne | Tout geste s'écrit d'abord sur le téléphone, puis part une seule fois ; heure du téléphone corrigée et marquée ; un refus garde la saisie |
| [0082](decisions/0082-blocage-chambre-et-signalements.md) | Maintenance : blocage des chambres, pannes du ménage | L'hébergement garde la liste de ceux qui retiennent une chambre ; elle revient à la vente avec le dernier. Une demande sans accord repart seule ; une panne du ménage devient une demande |
| [0083](decisions/0083-preventif-controles-contrats.md) | Maintenance : préventif, contrôles obligatoires, contrats | Un passage et un ordre par équipement suivi ; calendrier ou compteur, le premier atteint gagne ; seul le rapport fait avancer un contrôle ; aucun contrôle réglementaire n'est prérempli |
| [0084](decisions/0084-pieces-couts-indicateurs.md) | Maintenance : pièces, prestataires, coûts, indicateurs | Une pièce sort du stock une fois et revient à son coût ; pas de taux horaire par défaut : ce qui n'a pas de prix se dit ; coûts figés à la clôture, sans écriture ; nuits perdues comptées sur les blocages acceptés |
| [0085](decisions/0085-espaces-options-calendrier.md) | Événements : espaces, options, calendrier | Zéro chevauchement garanti par la base, montage et démontage compris, réunions de salles comprises ; option à échéance obligatoire, second rang qui passe devant ; capacité sans dérogation ; écrans sous `/banquets` |
| [0086](decisions/0086-evenements-devis-contrat.md) | Événements : devis, versions et contrat | Version figée à l'envoi, accord sur la remise pour le contenu exact, conditions obligatoires et jamais livrées, contrat établi à l'accord |
| [0087](decisions/0087-evenements-acomptes-facture.md) | Événements : acomptes, confirmation, annulation et facture | Acompte = encaissement du Socle, état des échéances calculé ; confirmation sans acompte et pénalité levée réservées au responsable ; barème du contrat signé, taxes comprises ; facture au plus grand du garanti et du réel |
| [0088](decisions/0088-evenements-fiche-jour-j.md) | Événements : fiche d'exécution et jour J | Fiche copiée du dossier à la diffusion, figée et versionnée ; seules les équipes dont la partie change confirment à nouveau ; allergies réservées à la cuisine et à la salle, effacées après un délai ; matériel rendu avant la facture |
| [0089](decisions/0089-contingent-de-chambres.md) | Événements : contingent de chambres | Un groupe ordinaire du PMS avec date de libération et prix négocié ; demandé après la confirmation, accordé selon les chambres libres ; sans nom à la date, elles reviennent à la vente sans pénalité |
| [0090](decisions/0090-consommations-evenement-bilan.md) | Événements : consommations, bilan et rapports | Addition portée au compte de l'événement dans une limite, ou comprise dans le forfait ; reprise telle quelle par la facture finale, une seule fois ; bilan figé avec la facture, coût inconnu jamais compté zéro |
| [0091](decisions/0091-linge-lieux-mouvements-inventaire.md) | Blanchisserie : types, dotations, états, mouvements et inventaire du linge | Linge compté par type et par lieu, l'état étant celui du lieu ; mouvements immuables, annulés par leur inverse ; sorties approuvées par une autre personne ; inventaire sans arrêter le linge |
| [0092](decisions/0092-lots-de-lavage-prestataire.md) | Blanchisserie : lots de lavage, prestataire et pertes | Linge parti compté au lavage et réservé à son lot ; reçu + manquant = envoyé, tenu par la base ; excédent hors du total ; manquant réclamé, rendu ou perdu avec accord ; prix convenu à la pièce ou au kilo, copié au départ ; facture des Achats comparée aux lots clos |
| [0093](decisions/0093-tickets-du-linge-des-clients.md) | Blanchisserie : tickets du linge des clients | Une seule facturation, chambre ou paiement direct ; prix et taxes copiés au dépôt ; correction par charges opposées ; réduction limitée au prix payé et accordée par une autre personne ; état « non réclamé » ; nom du client réservé à qui remet le linge |
| [0094](decisions/0094-linge-neuf-produits-uniformes-rapport.md) | Blanchisserie : linge neuf, produits, linge des chambres, uniformes et rapport | Linge neuf sorti du Stock dans le même geste ; manque signalé et demandé aux Achats ; produits consommés à la clôture d'un lot interne ; linge d'une chambre déplacé une fois par ménage, sans jamais le bloquer ; uniforme remis contre signature et réservé à la personne |
| [0095](decisions/0095-salaries-services-donnees-protegees.md) | Ressources humaines : salariés, services, affectations et données protégées | Dossier de l'organisation, jamais effacé ; un chef ne voit que son équipe ; données privées et de paiement chiffrées, consultations journalisées ; compte de paiement accordé par une autre personne ; choix R1 à R10 |
| [0096](decisions/0096-contrats-avenants-echeances-profil-social.md) | Ressources humaines : contrats, avenants, échéances, documents et profil social | Contrat signé figé, changé par avenant ; règle sociale absente jamais supposée, motif exigé ; profil social vide, valeurs RDC proposées avec leur source ; salaire chiffré et masqué ; aucun modèle juridique fourni ; mise à disposition entre sociétés |
| [0097](decisions/0097-planning-publication-mon-espace.md) | Ressources humaines : planning, publication et « Mon espace » | Planning publié figé, changé par une nouvelle version ; blocage, alerte avec motif, avertissement ; règle absente dite, jamais supposée ; accord du chef pour un renfort ; confirmation d'un changement tardif ; espace personnel sans permission, par le compte lié |
| [0098](decisions/0098-conges-absences.md) | Ressources humaines : congés, absences et compteurs | Solde fait de lignes immuables ; rien ne s'acquiert sans règle validée ; second accord au-delà d'un seuil ; le chef lit « Absent », le type reste au service RH ; l'accord libère les créneaux ; demandes hors de la boîte commune d'approbation |
| [0099](decisions/0099-pointage-feuilles-de-temps.md) | Ressources humaines : pointage et feuilles de temps | Tablette sans session, connue par sa clé ; code que seul le salarié connaît ; hors ligne, pointages chiffrés que la tablette ne relit pas ; pointages immuables, une correction est une ligne ; journée par service ; heures hors créneau comptées après réponse ; personne ne valide ses propres heures |
| [0100](decisions/0100-classement-des-heures.md) | Ressources humaines : classement des heures | Durées seulement, aucun montant ; aucune règle active sans validation ; minutes classées à l'heure réelle ; seuil de la semaine, et du jour si la règle est validée ; un compte par employeur ; nuit en plus des autres catégories ; classement relu, figé à la clôture (HR-L7) |
| [0101](decisions/0101-elements-variables-de-paie.md) | Ressources humaines : éléments variables de paie (HR-L7) | Période par société, sans trou ; contenu = dû moins déjà transmis, donc régularisation automatique ; clôture figée par la base ; primes et retenues accordées par un autre ; verrou des chefs dès le contrôle ; export CSV ou Excel avec codes, motif, empreinte et expiration ; aucun salaire calculé |
| [0102](decisions/0102-formations-materiel-arrivees-departs.md) | Ressources humaines : formations, matériel, arrivées et départs (HR-L8) | Exigence par fonction ou service, alerte ou blocage des nouveaux créneaux ; certificats figés ; matériel non rendu sans retenue ; un départ porte une seule date partout, se prévisualise et s'annule avant sa fin ; fin d'accès portée par le CORE ; aucun préavis proposé |
| [0103](decisions/0103-echanges-besoins-pourboires-rapports.md) | Ressources humaines : échanges, besoins calculés, pourboires et rapports (HR-L9) | Trois accords, puis une nouvelle version du planning ; besoins proposés, jamais enregistrés seuls, sans valeur par défaut ; pourboires répartis une seule fois, figés, confirmés par une personne sans part ; rapports sans salaire, motifs d'absence à partir de cinq personnes |
| [0104](decisions/0104-accords-de-contact.md) | Relation client : accords de contact (CRM-L1) | Journal immuable par contact, canal, usage et société ; sans texte publié par l'organisation, rien ne se recueille ; après un retrait, seul le client redonne son accord ; contacts cités par empreinte à clé ; à la fusion, le refus l'emporte |
| [0105](decisions/0105-historique-des-clients.md) | Relation client : historique et mesures (CRM-L2) | Un message dit quel objet a changé, le module d'origine redit ce qu'il raconte ; montants tirés des seules factures du Socle et journalisés à la lecture ; une facture payée par un autre reste à part ; les autres hôtels se résument à « Client connu du groupe » |
| [0106](decisions/0106-connaissance-du-client.md) | Relation client : préférences, remarques, anniversaires et demandes (CRM-L3) | Préférences d'un catalogue relu, jamais en texte libre ; une observation d'équipe se confirme après deux jours ; anniversaire donné par le client, jamais lu sur sa pièce ; remarques figées après 24 heures ; fichier d'accès produit à la demande et jamais gardé |
| [0107](decisions/0107-reclamations.md) | Relation client : réclamations et tableau de bord (CRM-L4) | Trois champs pour ouvrir, la gravité par des cases ; parole du client et journal figés ; sans responsable à temps, le dossier monte à la direction ; la personne mise en cause ne lit ni ne traite ; un geste se demande au dossier et se réalise dans son module, sous accord |
| [0108](decisions/0108-segments-de-clients.md) | Relation client : segments (CRM-L5) | Règle de critères fermés, « et », « ou », « sauf » ; aucun critère sensible ; un segment du groupe demande le droit partout ; analyse d’impact déclarée avant d’activer ; moins de cinq personnes, ni export ni total ; un export ne sort que les contacts avec accord |
| [0109](decisions/0109-campagnes-par-e-mail.md) | Relation client : modèles et campagnes par e-mail (CRM-L6) | Une campagne par établissement, rien sans domaine vérifié ; chaque contrôle refait juste avant chaque message ; au plus un envoi ; accord d’une autre personne au-dessus d’un nombre de destinataires ; ouvertures jamais suivies, résultat mesuré par le code cité ; durée d’un accord comptée depuis la dernière venue |
| [0110](decisions/0110-sms-messages-automatiques-avis.md) | Relation client : SMS, messages automatiques, questionnaires et avis (CRM-L7) | Canal SMS fermé sans prestataire ; coût compté par personne, jamais inventé ; un message automatique est une campagne sans fin, une seule version à la fois ; un questionnaire par 90 jours dans le groupe ; publication d’avis proposée à tous ; un avis se masque, sa note reste comptée |
| [0111](decisions/0111-fidelite-comptes-gains-niveaux.md) | Relation client : fidélité, comptes, gains et niveaux (CRM-L8) | Programme en versions datées, rien avant publication ; solde = somme des mouvements ; chaque facture se recalcule et seul l’écart s’écrit ; montée immédiate, descente et baisse d’avantage après 60 jours de préavis ; e-mails fixes sans offre |
| [0112](decisions/0112-utilisation-des-points-rapports.md) | Relation client : utilisation des points, valeur restante et rapports (CRM-L9) | Réserver, confirmer, consommer avec la facture ; une remise répartie avant taxe, jamais un paiement ; un avoir rend les points au prorata ; surclassement montré, jamais promis ; valeur arrêtée chaque mois sans écriture comptable ; rapports sans aucun nom |

## Décisions du Socle partagé validées (A1 à A7)

| Réf. | Décision |
|---|---|
| A1 | Codes en anglais (`customer.*`, `invoice.*`, `/api/v1/socle/…`) ; interface en français |
| A2 | Une permission donnée sur une entité juridique vaut pour tous ses établissements |
| A3 | Plafonds de remise portés par la limite de la permission `invoice.discount` |
| A4 | Demande d'approbation commune ; qui saisit n'approuve jamais |
| A5 | PDF avec ReportLab |
| A6 | PDF et pièces jointes chiffrés ; pièces jointes refusées sans antivirus |
| A7 | Clé d'idempotence dès L4 ; mode hors ligne avec le POS |

Les décisions S1 à S9 des spécifications du Socle sont reprises telles quelles (0008).

## Principes transverses (issus des décisions ci-dessus)

- **Isolation d'abord** : toute donnée cliente est protégée par la RLS PostgreSQL forcée, en
  plus du filtre applicatif. Une ressource d'une autre organisation répond 404.
- **Catalogue dans le code** : modules, permissions, menus, paramètres, rôles modèles et
  numérotations sont déclarés dans le code (catalogue et manifestes), jamais saisis en base.
- **Logique dans les services** : les vues valident et sérialisent ; toute écriture passe par
  un service, dans une transaction.
- **Pièces fiscales** : numéro pris dans la transaction (aucun trou), pièce émise immuable,
  correction par une nouvelle pièce, jamais par modification.
- **Traçabilité** : action sensible auditée avec avant et après ; données sensibles jamais
  écrites en clair dans l'audit.
- **Temps réel sans données** : un événement signale, l'API revérifie les droits.
- **Rien d'inventé** : pas de taux de change, de taxe ou de mention légale par défaut qui
  n'ait été validé (taxes et mentions RDC à confirmer avec un comptable).

## Points ouverts

| Sujet | Source |
|---|---|
| Facture normalisée et certification en RDC ; durée légale de conservation | 0010, comptable |
| Taxe de séjour, service, taux réduits selon la province | 0009, comptable |
| Passage en produit ou en dette des bons cadeaux expirés | Spécifications Socle, L6 |
| Points ouverts 14.4 des spécifications CORE | 0002 |
| Partition mensuelle du journal d'audit | 0002, avant la mise en production |
| Liste de mots de passe compromis (EN-SEC-02) | 0003 |
| Test de charge sur l'hébergement cible, test d'intrusion externe | 0007, avant la mise en service |
| Hébergement, environnements de recette et de production, protection de `main` | 0001 |
| Taille du paquet frontend (avertissement de Vite au-delà de 500 kB) | Constaté au build |
| Règlement de factures de plusieurs établissements par un seul encaissement | 0011 |
| Sort du solde des bons cadeaux expirés (produit ou dette) | 0013, comptable |
| Taxe sur un article offert | 0053, comptable |
| Taxe propre à la vente à emporter | 0054, comptable |
| Encaissement en espèces sans connexion : permis par la loi ? (`pos.offline_cash`, interdit d'ici là) | 0055, comptable |
| Part de la restauration dans une chambre avec repas compris ; imputation entre deux sociétés | 0052, comptable |
| Adaptateur réel de facture normalisée en RDC (certification) | 0014, comptable |
| Taxes d'achat, leurs taux et lesquelles sont récupérables ; traitement des écarts de prix | 0059, comptable |
| Plan SYSCOHADA révisé à remettre en fichier ; nature des comptes de classe 8 et réglages proposés à l'import | 0070, comptable |
| Comptes des pénalités, de la taxe de séjour, des bons cadeaux, des dépenses de petite caisse, des pourboires et des articles offerts | 0072, comptable |
| Écart de prix d'achat (charge ou stock, compte), remise d'un fournisseur, repas entre sociétés du groupe ; seuil d'accord des factures de frais (0 par défaut : toujours) ; format du fichier de chaque banque | 0074, comptable |
| Table de correspondance des états, proposée mais non officielle, à valider ; agrément éventuel du logiciel ; seuils du système minimal | 0070, 0075, comptable |
| Place des services et comptes sous le résultat brut d'exploitation ; droits sur un référentiel hôtelier déposé ; colonnes attendues par le logiciel du cabinet | 0077, comptable |
| À-nouveaux sans écriture ; comptes proposés pour l'inventaire ; classement des comptes dans les flux ; liste des notes annexes ; avances non réévaluées | 0078, comptable |
| Amortissement au mois, mois de sortie, comptes et taxe des cessions ; pondération du taux moyen, capitaux propres sans taux historique en consolidation ; modes dégressif et par unités d'œuvre | 0079, comptable |
| Contrôles techniques obligatoires en RDC et leur fréquence ; taux horaire du travail (sans valeur par défaut) | 0080, exploitant |
| Formats des relevés et des virements ; comptes 631, 4441 et 4449 ; exigibilité à l'encaissement et formulaires de taxe de la RDC | 0076, banques, comptable |
| Seuil d'écart de règlement (0 par défaut : aucun) ; comptes 656 et 756 des écarts de change | 0073, comptable |
| Taux de perte au lavage à partir duquel alerter (0 par défaut : aucune alerte) ; prix convenus avec le prestataire | 0092, client pilote |
| Tarif du linge des clients et famille de vente ; délai du service express ; plafond de dédommagement selon la loi locale (0 par défaut : aucun) | 0093, client pilote |
| Linge neuf : charge ou immobilisation | 0094, comptable |
| Programmes de lavage et doses ; déplacement automatique du linge après le ménage (non par défaut) | 0094, client pilote |
| Durée de conservation des dossiers du personnel ; hébergement hors de la RDC et déclaration du traitement ; certificat médical ; convention collective | 0095, conseil juridique local, **avant d'enregistrer de vrais salariés** |
| Personne désignée pour lire les comptes de paiement en clair (`employee.view_bank`, dans aucun rôle modèle) | 0095, client pilote |
| Règles sociales de la RDC (âge minimal, essai, contrats à durée déterminée) à vérifier puis à valider dans l'écran ; textes des contrats, avenants et attestations | 0096, conseil juridique local, **avant de signer un vrai contrat** |
| Repos minimal entre deux journées (11 h : proposition du projet, sans texte), durée normale de la semaine, seuil des journaliers | 0097, conseil juridique local, **avant de publier un vrai planning** |
| Congé annuel en RDC : jours par an (12 ou 18 selon les sources), ancienneté, décompte, maladie pendant un congé, report en fin d'année ; paie de chaque type d'absence | 0098, conseil juridique local, **avant d'accorder de vrais congés** |
| Heures supplémentaires en RDC : seuil par jour, par semaine ou les deux ; tranches et majorations ; taux d'un jour férié (aucun trouvé) ; férié tombant un jour de repos ; plafonds ; repos à récupérer | 0100, conseil juridique local, **avant la première clôture de paie** |
| Logiciel de paie du client pilote et ses codes ; durée de garde des fichiers de paie (30 jours) ; retenues permises par le droit local | 0101, client pilote et conseil juridique local, **avant le premier export** |
| Préavis de licenciement et de démission en RDC (durée, ancienneté, jours ouvrables ou de calendrier) ; formations obligatoires par poste ; documents de fin de contrat ; durée de garde des dossiers après un départ | 0102, conseil juridique local, **avant le premier départ réel** |
| Traitement fiscal et social des pourboires ; écriture de leur versement | 0103, expert-comptable, **avant la première répartition réelle** |
| Textes d'accord de contact et leur durée ; garde des fiches signées après une anonymisation ; prestataires hors de RDC | 0104, conseil juridique local, **avant le premier recueil réel** |
| Délai de réponse aux demandes d'un client (30 jours), garde des remarques (36 mois), contenu du fichier d'accès | 0106, conseil juridique local |
| Points d'un départ et d'une recouche, travail d'une personne par jour | 0103, à mesurer avec l'hôtel pilote |
| Montants d'auto-validation et de justificatif (0 par défaut : toujours) ; comptes de liaison 18 et comptes réservés aux automatismes | 0071, comptable |
| Paliers et étapes d'approbation, tolérances de quantité ; écart de prix toléré à la facture et plafond du Directeur | 0059, 0068, porteur du projet |
