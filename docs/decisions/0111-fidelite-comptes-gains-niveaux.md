# 0111 — Relation client : fidélité, comptes, gains et niveaux (lot CRM-L8)

Spécifications CRM, sections 8, 10.2, 11.3 et 15. L'utilisation des points (8.4), leur valeur restante (8.5) et les rapports viennent avec CRM-L9.

## Programme

- Un programme par organisation. Ses règles, ses niveaux et son règlement forment **une version datée**, figée à la publication. Rien ne s'applique avant ; les chiffres du premier brouillon sont les exemples des spécifications, et le règlement est vide : l'application n'en invente aucun.
- Une version qui retire quelque chose (taux, valeur, famille, avantage, condition de niveau, délai d'expiration) prend effet 60 jours plus tard au moins, comme la fin du programme. Les membres sont prévenus par e-mail.
- Un niveau publié se renomme ou change de conditions ; il ne se retire pas, car des membres le portent.
- Régler le programme demande `loyalty_program.manage` **dans tous les établissements**. Chaque établissement rejoint ou quitte le programme à une date. Tant qu'il participe, le module ne se désactive pas.

## Points

- Le solde est toujours la **somme des mouvements**, jamais une valeur gardée. Un mouvement ne se modifie ni ne se supprime (déclencheur en base).
- Une facture se recalcule entière à chaque message, et seul **l'écart** s'écrit : un message rejoué ne change rien ; un avoir ou un chèque impayé reprend les points au taux et au multiplicateur d'origine, même si le solde devient négatif.
- Une facture compte quand elle est soldée et, pour un séjour, une fois celui-ci terminé. Le niveau est celui du jour du départ.
- Le bénéficiaire est la personne facturée. Une société n'a pas de compte ; les nuits qu'elle paie comptent pour le niveau de l'occupant.
- Une centrale exclut **les nuits**, pas le dîner de la même note : lui est vendu par l'hôtel. Les pénalités d'annulation ne donnent jamais de points.
- Une vente antérieure à l'adhésion ne donne rien, sauf celle du jour même.
- Sans taux connu vers la devise principale, une facture ne donne aucun point.

## Niveaux et expiration

- Montée immédiate, sur 12 mois glissants : nuits **ou** points. Deux chambres aux mêmes dates font un seul séjour.
- Descente à l'anniversaire du niveau, jamais sans 60 jours de préavis : si l'avertissement part en retard, la descente recule d'autant.
- Les points expirent d'un bloc après le délai publié sans gain, après un préavis de 60 jours.
- Une tâche passe chaque heure, de 8 h à 20 h.

## E-mails au membre

Bienvenue, changement de niveau, préavis et nouveau règlement sont des **textes fixes du système**, sans aucune offre. Ils parlent du compte que le client a demandé : ils ne passent donc pas par l'accord commercial. Une offre liée à la fidélité reste une campagne, avec accord. Les segments « membre » et « solde » et les champs `{niveau}` et `{solde}` servent à cela ; aucun déclencheur de message automatique n'est ajouté.

## Abus

- La vente faite par le membre lui-même laisse un mouvement à zéro point et prévient les responsables. Son compte se reconnaît par un lien déclaré, ou par le même e-mail ou téléphone.
- Un ajustement demande un motif. Au-dessus du seuil publié, il attend l'accord d'une autre personne (approbation `loyalty_adjustment`, comptée en points) : **le circuit doit être réglé**, sinon il est refusé. Trois ajustements en 30 jours sur un compte se signalent.

## Fiches réunies ou anonymisées

Un seul compte reste, avec le niveau le plus haut ; ses mouvements s'ajoutent. À l'anonymisation, le compte est clos, ses points perdus, ses motifs effacés ; les mouvements restent, sans nom.

## Droits

`loyalty_account.view/create` : réceptionniste, chef de salle ; `+ adjust` : Responsable relation client ; `+ approve` et `loyalty_program.manage` : Directeur ; `view` seul : Chargé de marketing. Rôles modèles, version 77.

## À décider hors du code

Valeur du point, niveaux et avantages (client pilote) ; règlement (juriste local) ; traitement comptable et fiscal des points (expert-comptable).
