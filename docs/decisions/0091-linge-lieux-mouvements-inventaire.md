# 0091 — Blanchisserie : types, dotations, états, mouvements et inventaire du linge (lot BL-L1)

Spécifications Maintenance, Blanchisserie et Événements, sections 6.1, 6.2 et 6.4.

## Compter

- Le linge se compte **par type et par lieu**, jamais pièce par pièce (M6).
- **L'état du linge est celui de son lieu** : propre, en service, sale, en lavage, en réparation. Chaque lieu en a un seul ; le
  propre et le sale ne peuvent donc pas se trouver au même endroit (RG-LIN-06), et l'état ne se saisit jamais.
- L'activation crée cinq lieux, un par état. L'hôtel les renomme et en ajoute. L'état d'un lieu ne change que s'il est vide ; un
  lieu ou un type ne s'archive qu'une fois vide.
- Les quantités par lieu sont tenues à jour avec chaque mouvement et ne descendent jamais sous zéro (contrainte).

## Besoin

- Dotation = pièces × nombre × jeux. Le nombre de chambres vient de l'hébergement quand il est actif ; sinon il se saisit, comme
  les tables et les personnes.
- Trois jeux par défaut (`laundry.linen_sets`), réglable par type.
- Sans dotation, ou si un type de chambre ne se compte plus, le besoin est **inconnu**, pas nul. Un coût de remplacement non saisi
  reste inconnu.

## Déplacer

- Un geste porte plusieurs types ; il passe en entier ou pas du tout. Son identifiant vient de l'écran : renvoyé après une
  coupure, il ne compte qu'une fois.
- Un mouvement est **immuable** (déclencheur en base). Il s'annule une seule fois, par un mouvement inverse motivé. Annuler une
  mise en circulation ou une sortie demande le droit d'approuver les sorties.

## Sortir

- Rebut, perte ou vol, avec un motif. Au-delà de `laundry.approval_pieces` (0 par défaut : toujours), une **autre personne** approuve
  (RG-LIN-04). Le linge reste compté où il est jusque-là.
- Le coût de remplacement du moment est copié sur le mouvement.

## Inventorier

- Un lieu à la fois, à l'aveugle : la quantité annoncée n'apparaît qu'une fois le comptage terminé.
- **Le linge continue à bouger.** Chaque ligne garde la quantité annoncée à l'instant où elle est comptée ; seul l'écart
  s'applique à la validation. C'est différent de l'inventaire du stock, qui bloque le dépôt : les étages ne peuvent pas s'arrêter.
- Un type non compté ne change pas ; zéro se saisit.
- Un écart au-delà de `laundry.approval_pieces` demande un motif. Qui a compté ou remis la feuille ne la valide pas.

## Droits

- Nouveau rôle modèle « Linger » : voir, déplacer, compter. La gouvernante et le directeur approuvent aussi les sorties et les
  inventaires. Les réglages restent à l'administrateur (section 15).

## Limites

- Lots de lavage, sous-traitance et pertes au lavage : BL-L2. Tickets des clients : BL-L3.
- Le linge neuf se met en circulation à la main : pas de lien avec le Stock ni les Achats, ni d'alerte de manque avant BL-L4.
- Les draps ne passent pas au sale tout seuls après le ménage ; les uniformes ne sont pas suivis par personne (BL-L4).
- La durée de vie en lavages se saisit, sans être encore suivie : il n'y a pas de lot de lavage.
