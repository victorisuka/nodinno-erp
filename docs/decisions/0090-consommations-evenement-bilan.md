# 0090 — Événements : consommations du point de vente, bilan et rapports (lot EV-L6)

Spécifications Maintenance, Blanchisserie et Événements, sections 9.5, 10.4 à 10.6, 11 et 12.5.

## Qui tient quoi

- Le point de vente tient la commande et l'addition ; les Événements tiennent la limite, ce que le forfait comprend et ce que la
  facture finale reprendra. Un seul point de passage de chaque côté : `pos/services/banquets.py` et `events/services/tabs.py`.
- Les deux modules sont facultatifs l'un pour l'autre. Dossier, article et addition se citent **sans clé étrangère**, avec le
  numéro et le nom qu'ils avaient.
- Un restaurant sert les événements de son établissement, ou de celui auquel il est rattaché dans la même entité juridique : la
  règle des chambres (0052).
- Le serveur ne voit que le numéro et le nom de l'événement, la limite et le reste ; rien du client.

## Régler

- Rien n'est ouvert d'office. Après la confirmation, le dossier fixe une **limite** (devise du contrat, taxes comprises), une liste
  d'**articles compris**, ou les deux. Sans limite, chacun paie ; sans liste, rien n'est compris.
- Un article compris se compte au total ou par personne ; le nombre suit alors le nombre garanti.
- Ni la limite ni une quantité ne descendent sous ce qui est déjà servi.

## Servir

- La commande se rattache à l'événement, du jour de l'événement jusqu'à sa facture. Ensuite, chaque addition se règle comme
  d'habitude, sur une chambre, ou **au compte de l'événement**, avec un bon à signer qui ne vaut pas facture.
- Le reste affiché compte aussi les commandes ouvertes. L'alerte vient à 80 % de la limite (`events.tab_warning_percent`), valeur
  proposée, réglable.
- Au-delà de la limite, il faut l'accord d'un responsable ou le nom de l'organisateur qui accepte. La part en dépassement et
  l'accord restent sur l'addition.
- Une addition n'entre qu'une fois au compte (RG-EXE-02), contrainte en base. Elle s'annule au point de vente avec un motif, tant
  que l'événement n'est pas facturé : elle redevient à payer.
- Ce qui est compris sort de l'addition, pas du stock ni du coût matière. Au-delà de la quantité prévue, l'article se paie.
- Tout cela demande le réseau : hors ligne, la commande se saisit, mais ne se rattache pas.

## Facturer

- La facture finale reprend chaque addition avec les prix, remises et taxes que le client a vus ; les mêmes articles au même prix se
  lisent sur une ligne. Les taxes ne se recalculent pas.
- Une devise différente se convertit au taux du jour où l'addition est portée au compte.
- Une commande encore ouverte retient la facture (RG-EXE-05). Un événement où l'on a déjà consommé ne s'annule pas : il se termine
  et se facture, ou les consommations s'annulent d'abord.
- L'addition portée au compte n'est ni un encaissement ni une facture : elle figure à part dans les rapports de vente. Seule la facture
  finale passe en comptabilité.

## Bilan et rapports

- Le bilan compare devis et réel, hors taxe, par famille. Il se fige avec la facture finale, dans le dossier, et se rouvre avec elle.
- **Un coût inconnu ne vaut pas zéro** : la ligne sort de la marge et l'écran dit combien de lignes manquent. Sans aucun coût connu, la
  marge s'affiche « – ».
- Le coût d'un article vient de sa recette ; celui d'une prestation, du devis ou du catalogue. La marge demande
  `event_quote.view_margin`.
- Rapports : occupation et chiffre à la date de l'événement, conversion à la date de la demande. Le taux compare les ventes aux dossiers
  décidés. L'export Excel laisse une trace.

## Limites de ce lot

- Pas de questionnaire de satisfaction : le module CRM n'existe pas encore.
- Un menu composé ne se met pas dans un forfait : ses plats se comptent un par un.
- Les articles compris n'entrent pas dans la marge du bilan : leur coût reste au point de vente.
- L'occupation se compte en jours, montage non compris ; elle ne connaît pas les jours de fermeture.
- Pas de rapport qui réunit plusieurs établissements.
