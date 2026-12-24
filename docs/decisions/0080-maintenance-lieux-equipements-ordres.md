# 0080 — Maintenance : lieux, équipements, demandes et ordres de travail (lot MT-L1)

Spécifications Maintenance, Blanchisserie et Événements, sections 3 à 5, 12 et 13. Choix N1 à N8 validés par le porteur du projet.

## Ordre et découpage

- Maintenance, puis Événements (préfixe `/banquets`), puis Blanchisserie. MT-L2 téléphone du technicien hors ligne ; MT-L3 blocage des
  chambres et signalements de l'hébergement ; MT-L4 préventif, contrôles et contrats ; MT-L5 pièces, coûts et indicateurs.

## Lieux (`/equipements`, onglet Lieux)

- Un arbre par établissement : bâtiment, étage, local, zone, chambre. Les chambres viennent de l'hébergement et le suivent par
  l'événement `room.saved` ; elles se modifient là-bas. Sans hébergement, l'arbre se saisit à la main.
- Un lieu s'archive vide ; sinon son contenu est déplacé dans le même geste.

## Équipements

- Une **famille** sert deux fois : classer les équipements et dire le type de problème signalé. Huit familles sont proposées au départ.
- Un équipement est dans un lieu, ou dans un autre équipement dont il suit les déplacements. Déplacements et relevés de compteur
  gardent leur historique ; un relevé ne se modifie pas (déclencheur). Un compteur ne recule que s'il a été remplacé.
- L'étiquette porte un code QR vers l'adresse du site. Il n'ouvre rien sans connexion ; qui n'a pas le droit de voir la fiche arrive sur
  le signalement, déjà rempli.
- La fiche désigne au besoin un fournisseur des Achats et une immobilisation. Rien n'est écrit en comptabilité.

## Demandes d'intervention (`/signaler-une-panne`, `/demandes-intervention`)

- **Signaler et créer un ordre deviennent deux droits.** Réceptionniste, serveur, chef de salle et magasinier passent de
  `work_order.create` à `maintenance_request.create` ; caissier et cuisine le reçoivent aussi. Les rôles personnalisés ne changent pas
  tout seuls : à revoir à la main.
- Priorité proposée : danger → urgente ; lieu inutilisable ou équipement vital → haute ; sinon normale. Le responsable la corrige.
- Une demande ouverte du même lieu et du même type est proposée avant l'envoi : s'y joindre évite le doublon.
- Délai de prise en charge réglable par priorité ; une demande en retard prévient le responsable, une seule fois.
- Résolue, une demande se rouvre pendant 48 heures ; l'ordre clos ne bouge pas, un nouvel ordre s'y rattache.

## Ordres de travail (`/ordres-de-travail`, `/planning-technique`)

- États : à planifier, planifié, en cours, en attente, terminé, clôturé, annulé. Exécutant : un technicien, une équipe ou un prestataire.
- **Le technicien termine, il ne clôture plus.** Un ordre urgent ou bloquant est toujours contrôlé par une autre personne ; un réglage
  étend le contrôle à tous, un autre autorise l'auto-contrôle, qui reste tracé.
- Le temps court de « Commencer » à « Mettre en pause » ou « Terminer » ; une personne n'a qu'un temps ouvert. Un temps saisi après coup
  se voit. Terminer exige que chaque point soit coché ou sans objet, et une solution si le lieu était indisponible.
- Garantie : confier un équipement garanti à un prestataire demande un motif.
- Un ordre correctif clôturé remet l'équipement en service et résout ses demandes. Annulé, il rend ses demandes au tri.
- Clôturé ou annulé, un ordre et ses points, temps et photos ne changent plus (déclencheurs).
- Un ordre ou une demande ouverts empêchent de désactiver le module.
- Les photos sont réduites et perdent leurs données de lieu. L'écran rappelle de ne photographier ni client ni papier.
- Rôle modèle ajouté : **Responsable technique**. Rôles modèles en version 50.

## Limites de ce lot

- « Lieu indisponible » est une information : **la chambre n'est pas encore retirée de la vente** (MT-L3). Les signalements de
  l'hébergement (`/signalements`) restent séparés jusque-là.
- Aucun coût calculé. Le taux horaire n'aura pas de valeur par défaut : le travail restera « non chiffré » tant qu'il n'est pas réglé.
- Avant MT-L4 : la liste des contrôles obligatoires en RDC est à fournir par l'exploitant ; Nodinno n'en invente pas.
