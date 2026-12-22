# 0047 — Point de vente : lieux, terminaux, carte et options (lot V-L1)

Spécifications du POS, sections 3 et 14.5 ; adaptations C4, C5, C6 et C9 (décision 0046).

## Décisions

- **Application `apps/pos`**, code `pos`, routes `/api/v1/pos/`. Sa déclaration provisoire quitte le
  catalogue ; `order.*` et `cash_session.*`, déjà publiés, sont repris tels quels.
- **Un appareil se déclare en deux temps** : le responsable obtient un code valable quinze minutes et
  une seule fois, l'appareil l'échange contre sa clé. La base ne garde que des empreintes. La clé seule
  n'ouvre rien : une personne connectée reste exigée. La révocation est définitive.
- **« Épuisé » vaut pour la journée d'exploitation** où il est posé, ou jusqu'à nouvel ordre. L'état
  revient de lui-même, à la lecture : aucune tâche programmée ne peut l'oublier. La quantité restante
  suit la même règle ; elle baissera à l'envoi (V-L3).
- **Mise en vente** : sans prix, sauf prix libre, un article n'est pas vendable. Sans taxe en vigueur sur
  sa famille, il l'est, avec un avertissement (C4).
- **Deux sortes d'options** : choix (cuisson, accompagnement, supplément) et retrait, jamais payant ni
  obligatoire. La note libre et l'allergie se saisissent sur la ligne de commande (V-L2).
- **Rien ne se supprime** : une famille, un poste ou un groupe encore utilisé refuse l'archivage et dit
  par quoi.
- **Un brouillon d'établissement supprimé** efface les données par défaut de ses modules (`discard`
  dans le manifeste). Sans cela, la suppression échouait déjà pour un hôtel dont le PMS était actif.

## Écarts avec les spécifications

| Point | Choix |
|---|---|
| « Remise à zéro des articles épuisés », réglage du point de vente (14.2) | Choisie au moment de marquer l'article, car un article se vend dans plusieurs lieux |
| Imprimante d'un terminal, sortie d'un poste (3.1) | V-L3, avec l'envoi |
| Prix par lieu et par période, menus composés | V-L7 |
| Recettes | V-L10 |
