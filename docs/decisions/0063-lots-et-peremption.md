# 0063 — Lots datés et péremption

EF-INV-01, EF-INV-07 et RG-REC-05 ; prévu par la décision 0059 (D3), juste avant les réceptions. Les spécifications
ne disent ni l'ordre de sortie ni le sort du stock existant : ces points sont décidés ici.

## Principe

- Le suivi se choisit **article par article** (non par défaut). Un article sans suivi ne change en rien.
- Un **lot** est un article, un dépôt, une date et, si le fabricant en donne un, un numéro.
- La quantité du dépôt reste la seule qui compte. Les lots la détaillent et ne la dépassent jamais ; la différence
  est du **stock sans date** : stock d'avant le suivi, surplus d'inventaire. Il se date ensuite, en une ou plusieurs fois.
- Ce que chaque mouvement a pris ou rangé, lot par lot, est écrit et figé par la base.

## Entrées

- La date est obligatoire. Une date passée est refusée ; une date proche demande une confirmation. Un produit est
  encore bon le jour de sa date.
- Un article peut entrer sur plusieurs lignes d'une même entrée, une par lot.

## Ordre de sortie

1. Le lot désigné par la personne, s'il y en a un.
2. Le stock sans date, arrivé avant le suivi.
3. Le lot dont la date est la plus proche.
4. Le périmé, en dernier : il se retire en perte. L'alerte ne doit pas disparaître parce qu'un plat a été vendu.

Une vente n'est jamais refusée. Un transfert emmène les lots. Une correction, un remboursement ou une ligne réduite
rend les dates prises, la plus lointaine d'abord. Un stock qui était négatif absorbe d'abord ce qui lui manquait.
Un inventaire compte l'article, pas chaque lot : un manque suit l'ordre de sortie, un surplus est sans date.

## Alertes

« Proche » : 7 jours avant par défaut, réglable par organisation, établissement et article. Une tâche regarde chaque
heure et prévient ceux qui saisissent les mouvements, une fois quand le lot approche, une fois quand il est périmé.

## Limites

- Arrêter le suivi d'un article efface ses dates en cours, pas l'historique des mouvements.
- Le coût reste le coût moyen de l'article, pas celui du lot.
- Reste à faire : inventaire lot par lot, transfert entre établissements, code-barres.
