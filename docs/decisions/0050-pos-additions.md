# 0050 — Point de vente : addition, partage, encaissement et remboursement (lot V-L4)

Spécifications du POS, sections 6.1 à 6.7 et 14.3 ; décisions V2, V4 et V6.

## Addition et partage

- **Une addition est une part de la commande** : complète, par convive, par article (quantités coupées
  permises) ou en parts égales. La somme des parts redonne le total au centime ; la dernière part prend
  l'arrondi.
- **Demander l'addition ne bloque pas la table.** Modifier la commande annule les parts en attente ; ce qui
  est réglé ne bouge plus, et une quantité réglée ne s'annule plus : elle se rembourse.
- **La note porte « Note, ne vaut pas facture »** ; elle n'a pas de numéro fiscal.
- **Un prix taxes comprises le reste** : le total réglé est celui de la carte ; le hors taxe s'en déduit,
  avec les taxes copiées à la saisie de la ligne.

## Encaissement

- **Une part se règle d'un bloc** : facture du Socle, paiements et affectations dans une transaction, ou
  rien. Une clé d'idempotence évite le double encaissement après une coupure.
- **Plusieurs moyens et plusieurs devises** ; « tout le reste » est calculé par le serveur. La monnaie peut se
  rendre dans une autre devise de la caisse.
- **Encaisse qui a une caisse ouverte** à son nom et rattachée au lieu. Carte et Mobile Money
  demandent une référence.
- **Reste dû** : sur le compte d'un client (plafond du Socle, commandes de chambre comprises), ou
  « client parti sans payer », décision d'une personne qui a `bill.refund`, avec motif.
- **Total nul** : aucune facture ; un motif, et l'accord d'un responsable par PIN si la personne ne peut pas annuler seule.
- **La dernière part réglée clôt la commande** et libère la table.
- **Comptoir** : un réglage du lieu fait payer d'abord ; le règlement envoie alors en préparation.

## Ticket, facture nominative, remboursement

- **Le ticket est la facture, en 80 mm** ; dès la deuxième impression il porte « DUPLICATA » et
  l'impression est tracée.
- **Mettre un nom après coup** : un avoir total, puis une facture identique au nom du client. Les paiements
  sont réaffectés sans mouvement d'argent.
- **Rembourser** : un avoir sur les lignes choisies, puis l'argent rendu par le moyen d'origine. Les seuils
  et le second accord du Socle s'appliquent. Le retour en stock est noté pour le lot V-L10.

## Droits

`bill.view`, `bill.create`, `bill.settle`, `bill.refund`. Le Serveur demande l'addition mais n'encaisse pas ;
le Chef de salle encaisse ; le Directeur rembourse. Nouveau rôle modèle « Caissier ».

## Limites connues

| Sujet | Suite |
|---|---|
| Certification du ticket : aucune mention fiscale n'est ajoutée | Réponse du comptable (0014) |
| Les taxes copiées à la commande ignorent l'exonération d'un client nommé au paiement | À trancher avec le comptable |
| Un paiement par bon cadeau ne se rend pas en espèces | Voulu |
| Le crédit n'est gardé que pour un client nommé avant le paiement | Un paiement ne change pas de client |
| Le ticket s'ouvre en PDF : l'impression passe par le navigateur | Agent d'impression (V-L3 bis) |
| Pourboires, transfert de session, rapports | V-L5 |
