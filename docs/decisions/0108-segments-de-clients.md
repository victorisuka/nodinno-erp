# 0108 — Relation client : segments (lot CRM-L5)

Spécifications CRM, section 6. Un segment est une règle qui désigne des clients ; il ne donne aucun droit de leur écrire et rien n'en découle, ni prix ni refus.

## La règle

- Des critères connus du code (`services/criteria.py`), assemblés en groupes : « et » ou « ou » dans un groupe, « et » ou « ou » entre les groupes, et des groupes « sauf ». Deux niveaux, pas plus.
- **Aucun critère sensible n'existe** : un code inconnu est refusé (`CRITERE_INTERDIT`). Une préférence réservée à la demande du client, comme un repas lié à sa religion, ne sert pas à choisir non plus.
- La règle est gardée en JSON après relecture. Une valeur saisie n'entre dans une requête que comme paramètre.
- « Plus de trois séjours » s'écrit « au moins 4 ». « Au plus » et « zéro » comptent aussi ceux qui n'ont aucun fait. « Pas depuis 9 mois » suppose d'être déjà venu.
- Les sept segments fournis sont des points de départ à copier ; aucun n'est créé d'office.
- Les critères de fidélité, de campagne reçue et de note donnée viendront avec leurs lots.

## Qui y entre

- Les clients connus de l'historique des établissements visés. Ni archivé, ni anonymisé, ni de passage, **ni mineur** : l'âge n'est pas un critère, il écarte.
- Les nuits d'une **société** sont celles qu'elle a payées, une chambre à la fois. Le séjour cite donc maintenant son payeur, sa sorte de vente et son type de chambre ; la visite, son point de vente. **L'historique d'avant ce lot se relit une fois** depuis les réglages de la relation client.
- Un montant est hors taxe, avoirs déduits, dans la devise principale. Une facture sans taux ne se convertit pas ; l'écran le dit.

## Portée et droits

- Un segment porte sur un établissement ou sur tout le groupe. Celui du groupe ne se lit qu'avec le droit **dans tous les établissements** où le module est actif : personne ne compte des faits qu'il ne peut pas voir (RG-SEG-03).
- `segment.view`, `segment.create` : Chargé de marketing et Responsable relation client (rôles modèles, version 74). `segment.export` n'est dans aucun rôle modèle : une personne désignée.
- Un critère de montant demande `customer_profile.view_amounts` ; un segment qui en cite un reste invisible sans ce droit, car y être dit déjà combien on a payé. Les noms demandent `customer_profile.view`.

## Vie

- Brouillon, actif, archivé. L'appartenance se recalcule chaque nuit, à chaque changement de règle et à la demande ; entrées et sorties sont datées.
- **Avant d'activer, l'organisation déclare son analyse d'impact** (`crm.impact_assessment_done`, non par défaut ; loi du numérique, art. 245, selon les spécifications 5.4). Le logiciel ne la fait pas et ne juge pas son contenu.
- Une liste figée garde les clients d'un jour et la règle de ce jour. Un segment qui a servi s'archive ; seul un brouillon se supprime.
- « Pourquoi ? » relit les faits du client au moment du clic. S'il ne remplit plus la règle, l'écran dit qu'il sortira au prochain calcul.

## Petits nombres et export

- Moins de cinq personnes : ni export, ni montant total.
- L'export demande un motif et un usage. Il ne contient que les personnes et les contacts avec un accord **en vigueur ce jour-là** pour la société de l'établissement, même depuis une liste figée. L'exception « besoin légal » n'est pas proposée : elle reste à définir.
- Le fichier est produit à chaque appel, remis à la personne connectée et jamais gardé ; il n'y a donc ni lien, ni fichier chiffré. Chaque export est journalisé et signalé aux responsables, sans seuil de volume inventé. Une session d'assistance n'exporte pas.

## Mesuré

- 100 000 clients et 500 000 faits sur le poste de développement : chaque comptage essayé tient sous 3 secondes ; premier calcul d'un segment de 100 000 clients, 22 secondes ; les suivants, 1 seconde.
