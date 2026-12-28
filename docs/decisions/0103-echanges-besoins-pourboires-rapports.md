# 0103 — Ressources humaines : échanges, besoins calculés, pourboires et rapports (lot HR-L9)

Spécifications Ressources humaines, sections 4.2, 4.5, 7.4 et 14. Suite des décisions 0097 (planning), 0099 (feuilles de temps), 0101 (paie) et 0102 (formations). Dernier lot du module.

## Échanges de créneaux

- Une personne propose un créneau publié à venir, depuis « Mon espace », à un collègue ou à tout son service. Elle peut demander un créneau de la même semaine en retour.
- On ne propose qu'à une personne du même service et de la même fonction, présente ce jour-là, et qui a un compte pour répondre.
- Trois accords : celui qui propose, celui qui prend, puis le chef. **Le créneau ne change de main qu'à la validation**, par une nouvelle version publiée du planning.
- Les contrôles du planning sont refaits pour ces deux personnes. Un blocage interdit l'échange ; une alerte demande un motif et le droit de passer outre. Une alerte déjà là
  avant l'échange ne le retient pas.
- Personne ne valide son propre échange. Si le chef est concerné, la demande va à qui publie pour tout l'établissement.
- Une proposition expire quand le créneau commence, change ou est libéré.

## Besoins calculés

- Quatre prévisions, chacune si son module est actif : ménage (départs et recouches), réception (arrivées et départs), couverts (réservés, ou moyenne des quatre mêmes jours passés,
  le plus grand des deux) et événements (personnel demandé sur une fiche diffusée).
- Les points d'un départ et d'une recouche, et ce qu'une personne fait en une journée, **n'ont aucune valeur proposée** : ils se mesurent dans l'hôtel. Sans règle, rien n'est calculé.
- Le chef voit chaque proposition avec ce qui l'explique, et garde ce qui convient. **Rien ne s'enregistre seul.** Le besoin accepté garde son origine et remplace celui du même créneau.
- La fiche d'événement gagne une entrée « Personnel demandé » : nombre, équipe et heures.

## Pourboires

- L'argent reste en compte de tiers, comme l'a posé la Comptabilité ; ici se calcule la part de chacun.
- Trois partages : chacun garde les siens (sans règle, c'est celui-là), selon les heures validées, ou selon les heures et un coefficient par fonction. Une règle vaut pour les
  encaissements à partir de sa date, jamais avant.
- La somme des parts est exactement le montant. L'écart d'arrondi va à la plus grande part.
- Un encaissement n'est réparti qu'une fois : la base le refuse. Repris au client après coup, il se déduit d'une répartition suivante.
- La confirmation est refusée si des journées attendent une validation, si les chiffres ont changé, ou à une personne qui a une part. Confirmée, la répartition est figée par la base.
- Hors du point de vente, les pourboires se saisissent à la main, dans la devise choisie.
- La part apparaît dans « Mon espace » et entre dans la période de paie de la société du contrat, sous l'élément « Pourboires ».

## Rapports

- Effectif, arrivées et départs, heures prévues et travaillées, absentéisme, heures supplémentaires avec la note du chef, congés restants, certifications exigées, points de ménage et
  couverts par heure travaillée. **Aucun salaire.**
- Les heures viennent des feuilles validées, jusqu'à hier. Les journées sans validation sont comptées à part.
- Les congés annuels et les récupérations ne sont pas de l'absentéisme.
- Les absences par motif ne s'affichent qu'à partir de cinq personnes, pour ne désigner personne.

## Non fait

- **Traitement fiscal et social des pourboires** : à confirmer par l'expert-comptable. Le logiciel ne calcule ni impôt ni cotisation.
- La Comptabilité reçoit l'événement `hr.tips_distributed`, mais aucune écriture de paiement automatique : le versement se saisit.
- Le coût du travail n'apparaît pas : il demanderait les salaires.
