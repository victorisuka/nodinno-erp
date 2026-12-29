# 0107 — Relation client : réclamations et tableau de bord (lot CRM-L4)

Spécifications CRM, sections 9.4 à 9.7, 10 et 14.3. Chaque réclamation a un responsable, une échéance et une réponse.

## Ouvrir

- Trois champs : quoi, qui, où. Tout employé avec un compte peut ouvrir un dossier ; il suit les siens, sans voir leur traitement. Sans fiche, un nom suffit.
- La gravité se dit par des cases, pas par un choix de priorité : sécurité ou vol, blessure ou indemnité (critique), chambre inutilisable (haute), client parti (basse). Sinon, normale.
- **La parole du client ne se réécrit pas**, et le journal du dossier non plus : la base refuse (`complaint_frozen`, `step_frozen`). Seul leur effacement passe, à l'anonymisation.

## Délais

- Ceux des spécifications (9.5), réglables par établissement. Ils partent de l'ouverture ; une nouvelle priorité les recalcule depuis ce moment, une réouverture les relance.
- Priorité basse : jours ouvrés, donc sans samedi ni dimanche. Les jours fériés comptent encore : aucun calendrier n'est supposé.
- Chaque minute : sans responsable à temps, le dossier monte à la direction. Réponse en retard : la relation client d'abord, la direction ensuite si rien ne bouge pendant un nouveau délai de prise en charge.
- Sept jours après sa résolution, un dossier se clôt seul. Le client réagit : il se rouvre sous le même numéro.
- « Répondu à temps » se juge à la première réponse et ne change plus.

## Personnes

- La **personne mise en cause** ne lit pas le dossier, ne le traite pas, n'approuve aucun de ses gestes et n'en reçoit aucune notification. Son nom est refusé dans une réponse au client ; il n'est ni dans le tableau de bord, ni dans le fichier d'accès du client.
- Blessure, indemnité ou menace de procédure : la réponse est réservée à `complaint.direct`, et seule la direction lève cette réserve.
- Notifications, audit et événements citent le numéro du dossier, jamais le client ni ses mots.

## Gestes commerciaux

- Le dossier **demande** une remise, un avoir ou un service offert, et en garde la valeur. Il ne crée aucune pièce : la facturation ou le service concerné réalise le geste avec ses propres droits, puis on note la référence.
- Au-dessus de `crm.gesture_approval_from`, circuit d'approbation commun (`complaint_gesture`). Le seuil vaut 0 : tout geste demande un accord, et **sans circuit réglé, aucun geste ne passe**. Un dossier ne se résout pas tant qu'un accord est attendu.
- Le Directeur approuve sans plafond ; l'organisation peut lui en donner un.

## Maintenance

- D'un geste, une demande part à la maintenance si elle est active et si la personne a le droit d'en signaler une. Elle cite le dossier, pas le client. Réparée, elle prévient le responsable du dossier (`maintenance.request_resolved`).

## Tableau de bord

- Ce qui attend maintenant, puis 90 jours : réclamations ouvertes, réponses dans le délai, motifs, nombre pour 100 séjours terminés. Clients venus et revenus en 12 mois, demandes sur les données.
- Les réclamations n'y paraissent qu'à qui les traite. Une réclamation qui le met en cause reste comptée sans lui être montrée.

## Droits

- `complaint.view/create/handle/close/direct` et `complaint_gesture.approve`. Rôles modèles : version 73. L'expert-comptable, extérieur à l'hôtel, n'ouvre pas de réclamation.
- Pendant une session d'assistance : ni nom, ni texte, ni photo.

## Reporté

- Réclamations nées d'un questionnaire ou d'un avis : CRM-L7. Points offerts en geste : CRM-L8. Campagnes et score au tableau de bord : avec leurs lots.
