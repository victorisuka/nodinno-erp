# 0106 — Relation client : préférences, remarques, anniversaires et demandes (lot CRM-L3)

Spécifications CRM, sections 4 et 11.4. L'équipe retient ce qui aide à mieux accueillir, et seulement ce qu'on pourrait lire au client.

## Préférences

- Elles se choisissent **dans un catalogue**, jamais en texte libre. Le code en fournit une liste ; l'organisation en ajoute ou en retire. Une valeur ajoutée se relit par qui détient `crm_config.manage` avant de servir.
- Santé, religion, opinions, origine et vie intime n'y ont pas leur place. Les mots de santé sont refusés, avec un renvoi vers les consignes de santé du PMS. Un repas lié à une religion ne s'ajoute que « à la demande du client ». Ce filtre ne reconnaît pas tout : la relecture reste la vraie protection.
- Dite par le client, ou choisie dans son pré-enregistrement, une préférence vaut tout de suite. **Observée par l'équipe, elle compte une fois par jour** ; après deux jours, un employé peut la confirmer. Avant cela, l'accueil ne la voit pas dans le résumé.
- Sans confirmation depuis 24 mois, elle passe « à vérifier ». Une valeur retirée du catalogue reste lisible chez ceux qui l'ont déjà.
- Le résumé montre trois préférences au plus, celles utiles à l'endroit : chambre, table ou événement.

## Anniversaire

- Jour et mois, donnés par le client. **Jamais tirés de la date de naissance d'une pièce d'identité**, recueillie pour une autre raison.
- La réception sait qu'il est connu, et ne lit la date que dans le résumé d'un séjour qui la contient. La période demandée est limitée à 60 jours, pour qu'on ne la retrouve pas de proche en proche.
- Le matin, une seule notification à la réception de l'hôtel où le client dort. Elle cite la chambre et la réservation, pas le nom. Le 29 février se fête le 28 les autres années.

## Remarques

- 280 caractères, lisibles par l'établissement ou par la seule relation client. L'auteur corrige pendant 24 heures ; ensuite on remplace, et l'ancienne reste tracée. La base refuse le reste (`note_frozen`).
- Un responsable masque une remarque avec un motif. Une remarque remplacée ou masquée ne se lit plus que par ceux qui peuvent masquer.
- Elles s'effacent après 36 mois sans passage du client (`crm.note_retention_months`). Le journal d'audit dit qui a écrit, jamais quoi.

## Demandes du client

- Accès ou effacement, enregistré une fois l'identité vérifiée. Réponse attendue sous 30 jours, avec un rappel 7 jours avant.
- Le fichier d'accès est un PDF **produit à la demande et jamais gardé** ; chaque production est journalisée. Il contient aussi les remarques masquées, sans leur auteur, et seulement les montants des factures du client. Le numéro d'une pièce y est masqué. Il signale que les consignes de santé se demandent à la réception.
- L'effacement se fait sur la fiche du Socle : l'anonymisation supprime préférences, remarques et anniversaire, et clôt la demande.

## Droits

- `customer_preference.edit` et `customer_note.create` : aussi le réceptionniste et le chef de salle. `customer_note.view_restricted`, `customer_note.hide` et `customer_profile.export` (sensible) : directeur et relation client. Rôles modèles : version 72.
- Rien sur un mineur ni sur le client de passage. Pendant une session d'assistance, les contacts sont masqués, les remarques vides et le fichier refusé.

## Reporté

- Réclamations et points de fidélité s'ajouteront au fichier d'accès avec leurs lots (CRM-L4 et CRM-L8).
- Le message d'anniversaire au client, qui demande son accord, vient avec CRM-L7.

## À valider avant la mise en service

- Le délai de 30 jours, la garde de 36 mois et le contenu du fichier d'accès, avec un conseil juridique local.
