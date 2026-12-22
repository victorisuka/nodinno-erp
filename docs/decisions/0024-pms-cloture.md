# 0024 — PMS, lot P-L8 : clôture de journée et rapports

## Choix

- **Date d'exploitation du PMS** (RG-PMS-04, décision B3) : le lendemain de la dernière
  journée clôturée (`pms_closure`) ; avant toute clôture, la journée de l'horloge (heure
  de bascule). Elle n'avance qu'à la clôture : une clôture oubliée laisse le travail
  continuer sur l'ancienne date (RG-CLO-05). Les pièces du Socle restent datées par
  l'horloge de l'établissement.
- **Contrôles bloquants** (11.2) : journée commencée à l'horloge (on ne clôture pas un jour
  futur), arrivées réglées (enregistrées, annulées ou non présentées), départs du jour
  enregistrés ou prolongés, aucune caisse ouverte (RG-CLO-03). Avertissements : clôture en
  retard, départ non soldé du jour.
- **Clôture atomique** (RG-CLO-01) : sous verrou de l'établissement, une nuitée par séjour
  en cours (RG-CLO-02, déjà garantie par la base), rapport figé, date avancée, événement
  `day.closed`, liste du ménage de la nouvelle journée. Tout ou rien.
- **Journée figée** : la base refuse toute modification ou suppression d'une clôture
  (déclencheur) ; une erreur se corrige par une charge sur la journée en cours (RG-CLO-04).
- **Rapport de clôture** : chambres, hors service, disponibles, occupées (nuitées postées
  pour la nuit), taux d'occupation (occupées / disponibles), revenu chambres hors taxe,
  ADR (revenu / occupées), RevPAR (revenu / disponibles), chiffre par type, arrivées,
  départs, non-présentations et pénalités, présents, charges du jour par famille.
- **Rapports** (11.3, RG-CLO-06) : une période se lit sur les rapports figés et se cumule
  avec les mêmes formules ; non-présentations et balance clients (folios ouverts et
  factures de folio dues) se lisent en direct. Par défaut, les sept dernières journées.
- **Clôture oubliée** : tâche Celery horaire `remind_late_closures` ; une notification
  `closure.late` par journée en retard aux personnes qui détiennent `closure.run`.
- Permissions `closure.run` (sensible) et `report.view`. Rôles modèles version 15 :
  Directeur (les deux), Comptable (rapports).

## Limites connues

| Sujet | Lot |
|---|---|
| Rapport par source et commissions | P-L9 |
| Exports (tableur) des rapports | à planifier |
| Corrections de nuitées dans le revenu figé : elles comptent dans les charges du jour où elles sont faites, pas dans le revenu de la nuit d'origine | — |
| Un départ le jour même de l'arrivée compte une nuit (départ au lendemain) | — |
