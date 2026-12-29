# 0112 — Relation client : utilisation des points, valeur restante et rapports (lot CRM-L9)

Spécifications CRM, sections 8.4, 8.5, 13.5, 14.2 et 14.4. Suite de la décision 0111.

## Utiliser des points

- Trois temps. **Réserver** (15 minutes pour confirmer), **confirmer** (la remise s'écrit sur l'addition ou le folio, 24 heures au plus), **consommer** (les points partent à l'émission de la facture, dans la même transaction). Tant que la facture n'existe pas, le solde ne bouge pas ; seul le disponible baisse.
- Le compte reste verrouillé pendant qu'on réserve : deux caisses au même moment ne dépensent jamais deux fois les mêmes points. Ordre des verrous : l'addition ou le folio, puis le compte.
- Le membre se prouve par un **code** (SMS dès qu'un prestataire est réglé, sinon e-mail) ou par une **pièce d'identité** montrée. Cinq essais par code, trois codes par réservation ; le code n'est gardé qu'en empreinte et n'entre pas au journal.
- Une réservation échue refuse l'émission (`RESERVATION_POINTS_EXPIREE`) et la remise se retire seule. Changer la commande retire aussi la remise : on l'applique de nouveau.
- Personne n'utilise des points sur son propre compte (RG-FID-07), même sous un code PIN.

## La remise

- C'est une **remise**, répartie sur les lignes avant taxe, jamais un moyen de paiement. Les taxes se recalculent à proportion par `taxes.reduced` et `taxes.shares`, au centime près.
- Elle laisse toujours quelque chose à payer : une facture à zéro n'existe pas dans le Socle.
- Au restaurant, elle vient après la remise d'un responsable, sur une part d'addition. La facture est au nom du membre. Une part avec des points ne se met ni sur une chambre ni sur un événement : les points servent alors sur le folio.
- Sur un folio, le payeur doit être le membre. La remise est une charge négative d'origine `fidelite` : elle ne se corrige ni ne se transfère, elle se retire.
- La facture garde `loyalty_ref`, `loyalty_points` et la part de remise de chaque ligne, figés à l'émission. Un avoir rend les points au prorata, une seule fois.
- Le Socle, la réception et le point de vente **n'importent pas** la relation client : elle s'inscrit dans `invoices.LOYALTY_HANDLERS` et dans les listes `DROPPED` de ces modules.

## Surclassement

Un niveau peut porter la case « surclassement ». L'écran de la réservation signale alors les chambres d'une catégorie plus chère encore libres sur toutes les dates. L'application **montre**, la réception décide : rien n'est promis ni changé tout seul.

## Valeur des points

- Points des comptes positifs multipliés par la valeur du point en vigueur ce jour-là. Un compte négatif ne réduit pas ce qui est promis aux autres.
- Chaque mois fini est arrêté une fois et ne change plus. Événement `crm.points_liability_calculated`.
- **Aucune écriture comptable** : le traitement appartient à l'expert-comptable.

## Rapports

Une page de nombres par établissement, un an au plus, **sans aucun nom** : clients revenus, ventes directes regagnées, nouveaux et connus, accords, campagnes, fidélité, réclamations, gestes et satisfaction. Les accords se lisent par équipe (rôle), jamais employé par employé. Ce qui n'a pas de base de calcul s'affiche vide, pas à zéro.

## Droits

`loyalty_account.redeem` : réceptionniste, chef de salle, Directeur ; `crm_report.view` : Directeur ; `loyalty_value.view` : Directeur et Comptable. Rôles modèles, version 78.

## À décider hors du code

Traitement comptable et fiscal de la remise et des points restants (expert-comptable) ; valeur du point et niveaux (client pilote) ; règlement (juriste local).
