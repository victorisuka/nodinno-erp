# 0086 — Événements : devis, versions et contrat (lot EV-L2)

Spécifications Maintenance, Blanchisserie et Événements, sections 9.2 à 9.5, 13.3, 14.1, 15.3 et 16.

## Une version envoyée ne change plus

- Chaque version est une ligne à part (`events_quote`). Une fois envoyée, elle est figée par des déclencheurs en base, lignes comprises.
  Un changement crée la version suivante, et l'écran montre les différences.
- Un seul brouillon et une seule version acceptée par dossier (contraintes en base).
- L'ancienne version reste valable jusqu'à l'envoi de la nouvelle. Accepter une version ferme les autres.
- Le PDF remis au client est gardé tel quel, avec son empreinte SHA-256. Avant l'envoi, le document porte la mention « PROJET ».

## Lignes, taxes, hébergement

- La taxe suit la famille de vente choisie par ligne, au taux du Socle à la date de l'événement (RG-DVS-03). Le régime de la location de
  salle n'est pas supposé : la famille « Services » est seulement proposée.
- Un forfait se déplie en lignes ; chacune garde sa taxe.
- L'hébergement est montré pour information, hors du total et sans remise : l'hôtel le facture lui-même.
- Devis dans la devise principale de l'établissement ; remise en pourcentage par ligne.

## Remise au-delà du plafond

- Le plafond de `event_quote.discount` est un **montant**, comme dans les circuits d'approbation communs (nature `event_discount`).
- L'accord vaut pour le contenu exact : toute modification le fait tomber. Pendant l'attente (`en_accord`), le devis ne se modifie pas.
- Sans circuit réglé, la demande est refusée avec son motif ; rien ne passe en silence.

## Coûts et marge

- Visibles avec `event_quote.view_margin` seulement. Le commercial voit et saisit le coût d'un prestataire. Les coûts masqués sont gardés à
  l'enregistrement. Les lignes sans coût sont comptées à part, jamais prises pour gratuites.

## Conditions

- Aucun échéancier, barème ou texte légal n'est livré. L'écran préremplit l'exemple des spécifications, en le disant. L'envoi est refusé tant
  que le devis n'a pas de conditions (`CONDITIONS_OBLIGATOIRES`).
- Le devis garde une copie des conditions au jour de l'envoi (RG-DVS-06).

## Accord du client et contrat

- Accord signé à l'écran, ou accord écrit joint (PDF ou photo). On garde le nom, la date, l'appareil et l'empreinte du document accepté.
- L'accord contrôle à nouveau les salles. Une demande reprend une option ; un second rang ne suffit pas (`ESPACE_OCCUPE`) ; un créneau changé
  depuis l'envoi impose une nouvelle version (`DEVIS_DEPASSE`).
- Le contrat est établi **à l'accord**, et non à la confirmation comme l'écrivent les spécifications : c'est ce texte que le client accepte.
  La confirmation, avec l'acompte, vient avec EV-L3.
- L'heure montrée est celle de l'établissement, à l'écran comme sur le contrat.
- L'anonymisation d'un client efface les documents et son identité ; les montants restent.

## Droits

- `event_quote.create/send` : Commercial événementiel et Directeur. `event_quote.discount` et `event_quote.view_margin` : Directeur.
  `event_config.manage` : administrateur. Rôles modèles en version 55. Durée de validité : `events.quote_days`, 15 jours.

## À valider avant la mise en service

- Avec le conseil local : valeur d'une signature à l'écran, texte des conditions, barème d'annulation.
- Avec le comptable : famille de vente de la location de salle.

## Limites de ce lot

- Pas d'acompte encaissé, de confirmation, d'annulation chiffrée ni de facture : EV-L3.
- Pas de devis en devise étrangère ni de remise en montant.
- Pas de lien de signature à distance : le client signe sur place ou renvoie son accord écrit.
