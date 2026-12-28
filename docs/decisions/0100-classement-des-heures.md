# 0100 — Ressources humaines : classement des heures (lot HR-L6)

Spécifications Ressources humaines, sections 5.3 à 5.6, 15.1 et 16. Suite des décisions 0096 (profil social) et 0099 (feuilles de temps).

## Règles

- Douze règles s'ajoutent au profil social : durée normale par jour, première tranche, majorations (deux tranches, repos, férié, nuit),
  début et fin de la nuit, plafonds de la semaine et de l'année, heures donnant un jour à récupérer. La durée de la semaine existait.
- Pour la RDC, les valeurs de WageIndicator (source secondaire) sont **proposées, jamais actives** avant la validation du responsable RH.
  Aucune valeur n'est proposée pour le taux d'un jour férié ni pour le repos à récupérer : aucune n'a été trouvée.
- La durée par jour ne compte que si elle est validée. Sans elle, seul le seuil de la semaine s'applique, comme dans l'exemple 5.4.
- **Sans règle, les heures restent « à classer »** et l'écran nomme la règle qui manque.

## Calcul

- La validation d'une journée garde les heures réelles retenues, à la minute (`figures.spans`). Une journée validée avant ce lot les
  retrouve dans ses pointages, si elles donnent la durée validée ; sinon elle est signalée.
- Une pause pointée est retirée à son heure. Une pause non pointée est placée au milieu du temps de présence.
- Chaque minute entre dans une seule catégorie : normale, première tranche, tranche suivante, repos, férié ou à classer. La nuit s'ajoute
  à ces catégories sans les remplacer. **Durées seulement : l'ERP ne multiplie rien par un salaire.**
- Un jour férié et la nuit se lisent à l'heure de l'établissement : après minuit, c'est le calendrier du lendemain. Le poste, lui, reste
  au jour où il commence, y compris pour choisir les règles en vigueur.
- Les heures de repos et de jour férié ne consomment pas les 45 heures. Elles comptent dans les plafonds, comme dans l'exemple 5.4.
- La semaine va du lundi au dimanche et se calcule entière. Chaque employeur a son propre compte.
- Un jour férié qui tombe le jour de repos suit la majoration la plus haute des deux. *À confirmer par le conseil local.*

## Jour de repos

- Qui a travaillé les sept jours n'a pas eu de repos : l'ERP retient le dernier jour travaillé hors planning, sinon le septième.
- Le chef ou le responsable RH peut dire le contraire, avec un motif lu par le salarié. Personne ne le fait pour soi.

## Lecture

- Le classement **n'est pas stocké** : il se relit depuis les journées validées et les règles datées. Une nouvelle règle ne change pas les
  jours d'avant sa date. La clôture de la période figera le résultat (HR-L7).
- Une heure faite mais refusée reste visible avec la réponse du chef. Une journée non validée ou contestée n'est pas classée.
- Un chef ne voit que les heures de son service ; les seuils comptent pourtant la semaine entière. Le salarié voit ses heures classées dans
  « Mon espace ».

## Repos à récupérer

- Si la règle est validée, un jour de repos travaillé crédite le compteur `recuperation`. Rouvrir ou corriger la journée ajoute la ligne
  inverse : le compteur reste immuable. Une contestation ne le change pas tant qu'elle n'est pas tranchée.

## Reporté

- Premier jour de la semaine de paie réglable, export et clôture : HR-L7. Rapport des heures supplémentaires avec motif : HR-L9.
