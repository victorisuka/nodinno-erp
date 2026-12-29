# 0105 — Relation client : historique et mesures (lot CRM-L2)

Spécifications CRM, section 3. Le CRM rassemble ce que les autres modules savent d'un client, sans rien corriger chez eux.

## D'où vient l'historique

- Un message dit seulement **quel objet a changé**. Le CRM redemande alors au module d'origine ce que cet objet raconte aujourd'hui, par son `services/history.py`, et remplace les faits de cet objet.
- Le direct, un message rejoué, une correction et la reconstruction suivent donc le même chemin. Il n'y a pas de deuxième calcul à tenir à jour.
- Le CRM ne lit jamais une table d'un autre module. Un module inactif n'est plus interrogé, et ses faits déjà connus restent.
- L'historique commence quand le module est activé dans l'établissement : une reconstruction reprend alors le passé. Elle se relance depuis les réglages, par lots de 200 objets, un seul passage à la fois par établissement.

## Le profil

- Il naît au premier fait et ne porte aucune identité : nom et contacts restent sur la fiche du Socle.
- Pas de profil pour le client de passage, ni pour une personne dont la date de naissance connue indique moins de 18 ans.
- Fusion et anonymisation se traitent dans la transaction du Socle. Après une anonymisation, les faits restent pour les rapports mais ne mènent plus à personne, même après une reconstruction.

## Ce qui compte

- **Séjour** : seulement une fois terminé. Plusieurs chambres aux mêmes dates, dans le même hôtel, font un seul séjour. Un occupant a son séjour ; la réservation reste celle du client principal.
- **Repas ou bar** : une addition payée au nom du client. Le petit-déjeuner compris dans le séjour n'en est pas un. Une société qui paie un repas n'a pas dîné.
- **Événement** : une fois tenu. Son titre n'est jamais copié, car il peut porter un nom. Ses commandes de banquet ne comptent pas en plus.
- **Client revenu** : deux séjours ou plus en douze mois.
- Les mesures sont gardées par profil et par établissement ; celles du groupe sont leur somme. Une tâche horaire suit celles que le temps fait changer.

## Les montants

- Ils viennent **des seules factures et avoirs du Socle**, hors taxe, avoirs déduits. Ils se calculent à la demande.
- Ils sont dans la devise de l'organisation, au taux copié sur la facture ; à défaut, au taux connu le jour de la facture d'origine. Sans taux, le montant reste dans sa devise et s'affiche à part : il ne s'additionne pas.
- Une facture payée par un autre (sa société, par exemple) n'est pas une dépense du client. Elle apparaît à part, « pris en charge par sa société ».
- La moyenne laisse de côté une facture entièrement annulée.

## Droits

- `customer_profile.view_summary` : quelques lignes sur la réservation, la réservation de table ou l'événement, sans montant.
- `customer_profile.view` : la liste, la fiche et le fil. `customer_profile.view_amounts`, sensible : les montants, et chaque consultation est journalisée.
- On ne voit que les établissements où l'on a ce droit. Pour les autres, une seule indication : « Client connu du groupe », sans nom d'hôtel ni chiffre.
- Rôles modèles : version 71.

## Reporté

- Le dossier complet d'un client (section 11.4) attend le lot CRM-L3, quand préférences et remarques existeront.
- Le tableau de bord vient avec les réclamations (CRM-L4).
- La durée d'un accord part toujours de la dernière décision du client (décision 0104) ; la dernière venue sera prise en compte avec les premiers envois (CRM-L6).
