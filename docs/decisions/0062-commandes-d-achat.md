# 0062 — Commandes d'achat (lot A-L3)

Spécifications Achats, section 5 ; suite des décisions 0059 à 0061.

## Commande et versions

- La commande porte ce qui n'engage pas d'argent : contact, note interne, date promise, référence du fournisseur.
  Tout le reste est dans une **version** : lignes, frais, taxes, dépôt, conditions, date souhaitée, note imprimée.
- Une version se modifie en brouillon, se fige à la soumission et entre en vigueur au dernier accord. Un déclencheur
  de la base refuse tout autre changement de son contenu. Seul un refus ou un renvoi rouvre une version soumise.
- Une seule version en vigueur et une seule en cours. L'ancienne reste valable jusqu'à l'accord de la nouvelle ; la
  commande redevient alors « approuvée », car la nouvelle version doit repartir chez le fournisseur.
- Une ligne garde sa clé d'une version à l'autre : les réceptions (A-L4) s'y rattacheront.
- Une ligne déjà approuvée garde sa conversion et sa taxe dans la version suivante, même si l'article ou la taxe
  ont changé depuis (RG-FOU-06).

## Écarts avec les spécifications

- **Fournisseur et devise** ne changent plus dès qu'une version est approuvée (la règle RG-BCO-04 l'interdit
  seulement après une réception). Le nouveau fournisseur recevrait sinon une « version 2 » d'une commande qu'il n'a
  jamais vue : on annule et on refait.
- **Dépôt** : un seul par version, pas par ligne. La réception pourra répartir.
- Une nouvelle version qui ne change rien est refusée.
- Tant que les réceptions n'existent pas, « Solder » est manuel, avec un motif.
- « Dernier prix » et « déjà commandé » viennent des commandes approuvées ; ils viendront des réceptions avec A-L4.

## Taxes d'achat

Une liste de l'organisation, **vide au départ** : nom, taux et « récupérable ou non », à saisir sur les indications
d'un comptable. Le prix d'achat est hors taxe, la taxe s'ajoute. Le taux est copié sur la ligne à l'enregistrement. Le calcul et les
arrondis restent ceux du Socle (`taxes.calculate`).

## Approbation

- Le montant soumis est le total toutes taxes et frais compris, converti au taux du jour, copié sur la version.
- L'approbateur voit le stock, les quantités déjà commandées, l'écart avec le prix convenu, la hausse depuis le
  dernier achat, ce que change une nouvelle version et l'alerte de fractionnement. Rien de cela ne bloque.
- Le fractionnement se signale quand les commandes rapprochées au même fournisseur demanderaient, ensemble, un autre
  circuit que cette commande seule.

## Bon de commande et envoi

- Le PDF est produit une fois, à l'accord, puis conservé chiffré. Avant l'accord il porte « PROJET » en travers de
  chaque page et ne s'envoie pas.
- Il suit le modèle `bon_commande` de l'entité juridique, sinon l'en-tête et la couleur du modèle des factures, dans la
  langue du fournisseur.
- Par e-mail, la commande devient « envoyée » quand le message est parti, pas quand on le demande. Un message dont la
  commande est annulée ou remplacée entre-temps ne part pas.
- Un autre moyen (téléphone, messagerie, main propre) se déclare avec son jour.
- Annuler une commande déjà transmise affiche l'avis à envoyer ; il ne part jamais seul.

## Prix cachés

Sans `supplier_price.view`, l'API renvoie des montants vides et refuse le PDF. Préparer une commande demande ce droit.
Un approbateur doit donc le recevoir aussi pour juger les prix ; le montant total reste visible dans sa boîte.
