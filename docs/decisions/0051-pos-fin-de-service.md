# 0051 — Point de vente : fin de service, pourboires et rapports (lot V-L5)

Spécifications du POS, sections 8.1 à 8.4 ; adaptation C3.

## Clôture et transfert

- **Une caisse ne se ferme pas tant qu'une commande ouverte y est rattachée**, même d'office. Le Socle
  n'importe pas le point de vente : il expose des contrôles (`cash.CLOSING_CHECKS`) que les modules
  complètent à leur démarrage.
- **Une commande passe à une autre caisse ouverte du même lieu**, seule ou avec toutes celles de la caisse,
  et chaque passage est tracé. Rien d'autre ne change : une note déjà demandée reste valable.
- **Ouvrir, transférer et régler verrouillent la caisse** : une clôture au même moment attend, puis voit la
  commande.

## Pourboires

- **Le pourboire s'ajoute au montant de l'encaissement** (`Payment.tip`), dans la même devise. Il ne règle aucune
  facture, n'entre ni dans le chiffre d'affaires ni dans les taxes, et n'est jamais un crédit du client.
- **La caisse et la banque le voient** : il entre dans l'attendu du tiroir et dans le montant cherché au
  rapprochement. Contrepasser l'encaissement l'annule aussi.
- **Il revient au serveur de la commande**, et figure sur le ticket et dans les rapports.
- Pas de pourboire avec un bon cadeau. Le remettre au serveur est un « Retrait » de caisse.

## Rapports

- **Quatre périmètres** : une caisse, un service, un point de vente, un jour ou une période de 31 jours au plus.
- **Le service d'une vente est celui de l'ouverture de la commande** : un déjeuner payé tard reste un déjeuner.
- **Le rapport lit ce qui est figé** : montants des additions, encaissements et avoirs. Aucune conversion ; chaque
  devise a son bloc.
- **Couverts et commandes comptent une fois**, avec la première part réglée.
- **Un remboursement compte le jour où il est fait**, dans la caisse de la personne qui rembourse. Il se lit à
  part, puis en « net ».
- **Une annulation reste dans la caisse où elle a été faite**, même si la commande change de caisse.
- **Le rapport d'une caisse s'ouvre après sa clôture** : avant, il montrerait l'attendu que le comptage à l'aveugle
  cache. À la validation, il est copié et ne change plus (`pos_sessionreport`).

## Droits

`order.transfer` : Serveur, Chef de salle, Caissier, Directeur. `pos_report.view` : Chef de salle, Comptable,
Directeur. Le caissier ouvre le rapport de sa propre caisse sans ce droit.

## Limites connues

| Sujet | Suite |
|---|---|
| Avec une seule caisse, les commandes se règlent avant la relève : aucune autre ne peut les reprendre | Rattacher deux caisses au lieu |
| Les pourboires sont suivis, pas répartis ni payés | Module ressources humaines |
| Imputations sur chambre ; remises et offerts | V-L6 ; V-L7 |
| Un remboursement antérieur à ce lot n'est rattaché à aucune caisse : il ne figure que dans les rapports par jour | Reprise des données |
