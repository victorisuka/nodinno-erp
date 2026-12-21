# 0015 — Socle partagé : facture partagée entre payeurs (complément du lot L3)

Section 5.5, RG-FAC-11, écran E47. Absente du plan des lots des spécifications, elle relève
des factures (lot L3) et a été réalisée après le lot L7.

## Choix

- **Groupe de facturation** (`socle_billinggroup`) : mode de répartition, devise, total de
  la note d'origine, et l'objet facturé (séjour, addition). Chaque part est une facture
  ordinaire (`billing_group`, `part_number`), avec son propre numéro et son propre client ;
  aucune facture n'est partagée à l'intérieur. Groupe et rang sont figés à l'émission.
- **Répartir et émettre d'un seul geste**, depuis le brouillon : mêmes contrôles qu'une
  émission (lignes, entité, remise et approbation, antidatage), taxes calculées à la date
  d'émission, puis une facture par payeur, numérotées dans l'ordre des parts. Tout ou rien.
  Le brouillon d'origine, sans numéro, est supprimé (RG-FAC-07).
- **Deux modes** : par lignes (chaque ligne va entière à un payeur, chaque ligne à un seul) ;
  par pourcentage (2 à 10 payeurs, pourcentages positifs totalisant 100). En pourcentage,
  quantités, remises, hors-taxe, taxes et totaux de chaque ligne sont répartis au prorata ;
  la dernière part reprend exactement le reste : la somme des parts égale le total
  d'origine au centime (RG-FAC-11). Une part nulle est refusée.
- **Aperçu** sans écriture (`split-preview`, `invoice.view`) ; émission avec `invoice.issue`.
- **Origine** (RG-FAC-12) : elle appartient au groupe ; un nouveau brouillon pour le même
  objet est refusé tant qu'une part du groupe n'est pas annulée.
- Chaque part publie `invoice.issued` avec `billing_group_id` et `part_number` ; le PDF
  indique « part n sur N d'un total de … ». Règlements et avoirs se font part par part.
