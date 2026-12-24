# 0077 — Analytique, résultat de l'hôtel et exports (lot C-L8)

Spécifications Comptabilité, sections 11 et 13.5 ; suite des décisions 0070 à 0076.

## Analytique (`/analytique`)

- L'analytique ne touche **jamais** la comptabilité générale. Elle s'écrit à part (`accounting_analyticentry`), et chaque écriture a
  un total nul **par compte** : la base le vérifie (déclencheur différé). Le total général est donc toujours le même (RG-ANA-01).
- Une **clé** porte ses parts : pourcentages (100 % exactement), surfaces, effectifs, ou un poids calculé chaque mois, chambres
  occupées des journées clôturées ou chiffre d'affaires validé. L'arrondi va à la dernière part.
- Une **répartition** déplace les charges (classe 6) d'un service vers les parts de sa clé. Sa base est faite des écritures validées
  et des reclassements du mois, jamais du résultat d'une autre répartition : l'ordre ne change rien.
- Répartir un mois refait seulement ce qui a changé : l'ancienne écriture est annulée, avec sa trace, et la nouvelle garde les poids
  utilisés. Un mois fermé ne se répartit plus. Une répartition en retard est un avertissement à la fermeture, pas un blocage.
- Un **reclassement** change le service ou l'établissement d'une ligne validée, en tout ou partie, avec un motif. Corriger
  l'écriture d'origine l'annule, ou le contre-passe si son mois est fermé.

## Résultat de l'hôtel (`/resultat-hotel`)

- Chaque service a une place : exploité, charges non réparties, après le résultat brut. Un service sans place s'affiche « à
  classer » : son montant reste dans le résultat net, il n'est pas caché.
- Présentation propre à Nodinno, **sans nom ni tableau d'un référentiel hôtelier déposé**. En utiliser un demande d'abord d'en
  vérifier les droits.
- Sous le résultat brut, quel que soit le service : dotations et reprises (68, 69, 79), financier (67, 77), hors activités
  ordinaires (81 à 86, 88), participation et impôt (87, 89).
- Le passage du résultat comptable au résultat affiché se lit ligne par ligne : ce qu'un établissement a reçu ou envoyé.
- Chambres disponibles et occupées, prix moyen : lus dans les journées clôturées du PMS, jamais recalculés. Tant qu'une journée passée
  n'est pas clôturée, aucun montant par chambre ne s'affiche. Un indicateur sans sa
  donnée ne s'affiche pas. Les comptes des coûts matière viennent des règles d'imputation publiées.
- Droit `management_report.view`. Un directeur ne lit que ses établissements ; la société entière exige le droit partout.

## Exports (`/exports-comptables`)

- Livres, balances et résultat en CSV ou Excel (20 000 lignes au plus en Excel). Écritures validées seulement.
- **Autre logiciel comptable** : un modèle de colonnes que le comptable adapte. Aucun format d'éditeur n'est supposé ; le modèle de
  départ reprend les dix-huit colonnes du fichier des écritures français, format public. Il ne vaut pas conformité fiscale.
- **Dossier de révision** : un ZIP avec livres, balances, résultat de l'hôtel, états si leur table est publiée, rapprochements et
  déclarations arrêtés, justificatifs (150 Mo au plus), note, sommaire avec empreintes.
- Chaque fichier remis laisse une trace figée : période, empreinte, dernier numéro de chaque journal. On sait ainsi combien
  d'écritures ont été ajoutées depuis. Le fichier lui-même n'est pas gardé.

## Reporté ou à trancher

- Place de chaque service et comptes sous le résultat brut : à valider par le comptable.
- Colonnes attendues par le logiciel du cabinet comptable : à demander, puis à essayer sur un mois.
- Axes point de vente, événement et immobilisation : non faits ; les lignes portent l'établissement et le service.
- Budgets, prévisions et consolidation : C-L10.
