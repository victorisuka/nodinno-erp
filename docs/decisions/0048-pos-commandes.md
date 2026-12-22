# 0048 — Point de vente : plan de salle et commandes (lot V-L2)

Spécifications du POS, sections 4.1, 4.3, 4.4 et 4.5 (avant l'envoi) ; décisions V2 à V4 et C8.

## Décisions

- **Le plan reçu remplace l'ancien**, sous la version du point de vente. Une table ou une zone absente
  s'archive ; une table où une commande est ouverte ne se retire pas. L'état d'une table se calcule.
- **Ouvrir demande une session de caisse** du lieu (RG-CMD-01) : celle choisie, sinon celle du serveur,
  sinon la seule ouverte. L'ouverture porte une `Idempotency-Key`. Une table occupée refuse, sauf si un
  second groupe s'y installe (`share`).
- **Ajouter n'exige pas de version, corriger l'exige.** Un ajout n'écrase rien ; il porte un
  `operation_id` créé par l'appareil et n'a qu'un effet, même renvoyé. Corriger, retirer ou annuler
  exige la version de la commande : sinon 409, et l'écran montre l'état à jour (RG-CMD-06).
- **Chaque geste est enregistré aussitôt.** Pendant une coupure, la saisie reste sur l'appareil et part
  au retour du réseau. Ce n'est pas le mode hors ligne (V-L9) : ouvrir l'écran demande le serveur.
- **Nom, prix, options, famille de vente et taxes en vigueur sont copiés** sur la ligne (V4). Deux gestes
  identiques d'une même personne s'additionnent sur une seule ligne.
- **Total** : avec des prix taxes comprises, la somme des lignes ; sinon la taxe s'ajoute, calculée par
  le Socle. Le détail fiscal définitif viendra avec l'addition (V-L4).
- **Une option obligatoire se choisit à l'ajout**, plus tôt que les spécifications (à l'envoi) : aucune
  ligne incomplète n'attend dans la commande.
- **Le nom du serveur se lit à part** : une personne de l'assistance n'est pas membre de l'organisation,
  et une jointure ferait disparaître sa commande.

## Permissions

| Code | Permet | Rôles modèles |
|---|---|---|
| `order.view_all` | Voir et compléter les commandes des autres | Chef de salle, Directeur |
| `order.set_price` | Saisir un prix libre (3.2 ; absent de la liste 14.1) | Chef de salle, Directeur |

Nouveau rôle modèle « Chef de salle ». Sans `order.view_all`, un serveur voit qu'une table est occupée
et par qui, pas la commande.

## Limites connues

| Sujet | Suite |
|---|---|
| L'envoi en cuisine n'existe pas ; l'écran le dit | V-L3 |
| La quantité restante est contrôlée à la saisie, elle baisse à l'envoi | V-L3 |
| Une commande ne se clôt pas, elle s'annule seulement | V-L4 |
| Fermer une caisse n'est pas bloqué par ses commandes ouvertes (RG-SRV-02) | V-L5, avec leur transfert |
| Changer de table ou de serveur, fusionner | V-L7 |
| Table réservée ; à emporter et en chambre | V-L8 |
