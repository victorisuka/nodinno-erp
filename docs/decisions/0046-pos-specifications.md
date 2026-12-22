# 0046 — Point de vente : spécifications et adaptations C1 à C9

Spécifications : `docs/specs/nodinno-erp-pos-specifications.docx`, fournies par le porteur du projet
le 22 décembre 2026. Décisions V1 à V9 du document reprises telles quelles. Elles remplacent un
premier jet rédigé le même jour, non conservé dans le dépôt.

## Déjà décidé

| Sujet | Décision |
|---|---|
| Prix de la carte | Paramètre par établissement ; taxes comprises par défaut en RDC. |
| Fermeture de caisse | Un caissier ferme sa session quand ses propres commandes sont encaissées ou transférées (RG-SRV-02). |
| Hors ligne | Un restaurant peut ouvrir sans lui (V-L9). |

## Adaptations validées le 22 décembre 2026

| Réf. | Constat | Décision |
|---|---|---|
| C1 | Le code PIN sert à autoriser une annulation dès V-L3, mais n'est livré qu'en V-L7. | Livrer le PIN en V-L3, avec les annulations. |
| C2 | L'écran de préparation est en V-L10, avec le stock, dont le module n'existe pas. L'agent d'impression (V-L3) dépend des modèles d'imprimantes, à choisir par le restaurant pilote. | Écran en V-L3, agent d'impression dès que les modèles sont connus ; stock seul en V-L10. |
| C3 | La clôture de caisse (V-L5) demande de transférer une commande, prévu en V-L7. | Transfert à une autre session en V-L5 ; tables et fusion restent en V-L7. |
| C4 | RG-CAR-02 refuse un article sans taxe. Dans le Socle, la taxe vient de la famille de vente, et une organisation peut n'avoir aucune taxe. | Famille de vente obligatoire ; sans taxe, l'écran avertit sans bloquer. |
| C5 | La taxe peut dépendre du mode (sur place, à emporter) ; le Socle ne connaît que la famille de vente. | Famille de vente « à emporter » facultative sur l'article. |
| C6 | `cash_session.open`, `.close`, `.validate` : la caisse livrée utilise `cash.use` et `cash.validate`. | Garder les permissions du Socle ; les deux codes déjà publiés restent sans effet. |
| C7 | PIN unique dans l'établissement : un refus « déjà pris » révèle le code d'un collègue. | Le serveur choisit son nom, puis saisit son PIN ; pas d'unicité. |
| C8 | Une commande est rattachée à une session, mais un point de vente peut en avoir plusieurs. | Celle du serveur s'il en a une, sinon la seule ouverte du lieu, sinon il choisit. |
| C9 | L'heure de bascule manque dans les paramètres pour un restaurant sans PMS. | Celle de l'établissement, déjà au CORE (6 h par défaut) ; avec le PMS, sa date d'exploitation. |

Conventions du code (décisions A1 et B1) : en-tête `X-Establishment-Id`, `customer_id` et non
`client_id`, noms d'événements sans préfixe (`bill.settled`, producteur `pos`).

## À ajouter au Socle

| Ajout | Lot |
|---|---|
| Taxes calculées depuis un prix taxes comprises, même pour une taxe « ajoutée » (cas de la TVA du profil RDC) | V-L4 |
| Ticket : présentation étroite d'une facture émise | V-L4 |
| Remises visibles sur une facture créée depuis un module | V-L4 |
| Règlement du client de passage repris sur une facture nominative (6.5) | V-L4 |
| Plafond de crédit d'une société, contrôlé aujourd'hui par le PMS (6.6) | V-L4 |
| Pourboires suivis hors ventes | V-L7 |

## Encore ouvert (section 15.6 des spécifications)

Avant V-L1 : taxe sur les offerts et la vente à emporter (comptable) ; C5 permet de commencer sans
la réponse. Avant V-L4 : certification des tickets (comptable), à reprendre avec la facture
normalisée, reportée. Avant V-L3 : imprimantes, tickets ou écran (restaurant pilote).
