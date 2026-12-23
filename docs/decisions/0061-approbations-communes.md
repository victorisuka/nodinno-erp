# 0061 — Approbations communes (lot A-L2)

Spécifications Achats, section 6 ; cahier des charges, 10.6 (EF-TRA-50 à 52). Suite de l'adaptation D4 (décision 0059).

## Un composant du CORE

- Le CORE porte les circuits, les demandes, les réponses et les délégations. Un module déclare ses types de pièces
  dans son manifeste (`ApprovalKind` : droit d'approuver, droit de régler, fonction prévenue de la réponse), puis
  appelle `approvals.submit`. Le CORE ne connaît ni la pièce ni sa table.
- Premier type déclaré : `purchase_order`. Les commandes l'utiliseront avec A-L3.
- Les remises et remboursements du Socle gardent leur circuit simple (décision A4) et leur écran « Approbations ».
  Les reprendre ici changerait des lots livrés sans besoin exprimé.

## Le circuit

- Des tranches de montant, de 1 à 5 étapes chacune, un rôle par étape. La dernière tranche n'a pas de montant : tout
  montant trouve ainsi ses étapes.
- Celui de l'établissement passe avant celui de l'organisation. Sans circuit, la soumission est refusée.
- Régler celui de l'organisation demande le droit partout, puisqu'il s'applique partout.
- Seul un rôle qui a le droit d'approuver entre dans un circuit ; un rôle utilisé ne s'archive pas.
- **Devise.** Un circuit porte la devise principale du lieu qu'il sert. Un établissement dans une autre devise doit
  avoir le sien : comparer 500 CDF à un seuil de 500 USD serait faux.
- Le circuit est copié sur la demande : un réglage changé ensuite ne vaut que pour les suivantes.

## Qui répond

Avec les droits du moment : le droit d'approuver dans l'établissement et le rôle de l'étape. À la dernière étape, le
plafond couvre le montant. Jamais l'auteur d'une version, jamais deux accords de la même personne.
La réponse garde l'auteur, le montant, la version et le commentaire, et ne change plus, même en base.
Une tentative refusée reste dans le journal.

## Délégation

- Elle prête un **rôle et un plafond**, pas la permission : la personne doit déjà pouvoir approuver dans un
  établissement commun. Déléguer ne donne donc jamais un droit que l'administrateur n'a pas accordé.
- Datée, dernier jour compris, arrêtée à tout moment. Elle ne se délègue pas à son tour.
- Le pouvoir d'un auteur, ou déjà utilisé sur la pièce, ne revient pas par un délégué.

## Rappel et blocage

- Un rappel par étape après `approval.reminder_hours` (24 h, réglable par établissement) ; l'étape est alors en retard.
- Si personne ne peut répondre, les administrateurs sont prévenus aussitôt avec la raison. Rien ne s'approuve seul.

## Limites

- Le plafond d'un rôle n'a pas de devise : il se compare à la devise principale de l'établissement.
- L'alerte de fractionnement (RG-APP-05) et les écarts de prix montrés à l'approbateur arrivent avec A-L3.
- Un administrateur ne peut pas déléguer à la place d'une personne absente.
- Les rôles modèles ont un plafond de 0 : chaque organisation doit le relever avant le premier dernier accord.
