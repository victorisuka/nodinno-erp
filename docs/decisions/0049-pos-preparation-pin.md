# 0049 — Point de vente : envoi, préparation, annulations et code PIN (lot V-L3)

Spécifications du POS, sections 4.5, 5.1, 5.2, 8.5, 10.2 et 14.5 ; décisions V3, C1, C2 et C7.

## Envoi et préparation

- **Un envoi crée un bon par poste**, numéroté dans la commande. Il porte un `operation_id` : renvoyé, il
  n'a qu'un effet. Un article sans poste passe directement à « servi », sans bon.
- **La quantité restante baisse à l'envoi**, pas à la saisie. Si elle manque, tout l'envoi est refusé.
- **Les gestes de la cuisine ne changent pas la version de la commande** : « Prêt » ne fait pas échouer
  la saisie du serveur.
- **Un bon prêt reste 15 minutes à l'écran**, ou jusqu'à ce qu'il soit servi ; « Reprendre » corrige un
  geste fait trop vite.
- **L'écran de préparation ne demande pas de code PIN** : il agit au nom du compte connecté, avec
  `preparation.execute` (rôle modèle « Cuisine »).

## Annulations

- **Une ligne envoyée ne se modifie plus** (déclencheur en base). L'annulation s'écrit à côté : quantité,
  motif, perte éventuelle, demandeur, accord. Elle ne se modifie ni ne se supprime.
- **Elle peut être partielle.** Le poste la voit barrée jusqu'à « J'ai vu ».
- **Déjà préparé = perte** : la quantité restante n'est pas rendue. Certain si le poste a dit « prêt »,
  sinon la personne l'indique.
- **Qui annule seul** : `order.cancel` sans plafond. Avec un plafond (Serveur : 0), il faut l'accord d'un
  responsable, donné par son propre code PIN sur le même terminal.

## Code PIN

- **Chacun choisit le sien**, avec son mot de passe : 4 à 8 chiffres, suites et répétitions refusées. Un
  responsable peut le retirer, jamais le lire ni le choisir.
- **Il ne vaut que sur un terminal déclaré** et n'ouvre que les droits de salle de la personne ; le
  serveur identifié remplace alors le compte connecté. Hors de la salle, le compte connecté reprend.
- **Cinq erreurs bloquent ce code 5 minutes sur ce terminal** et préviennent les responsables. Le CORE
  gagne `counted` : un refus y garde le compte de l'échec.
- **Verrouillage** au bout de `pos.terminal_lock_seconds` (60 par défaut), en quittant la salle, en
  rechargeant la page, et de toute façon après 12 h. Les saisies en attente restent à leur auteur.
- **Sans aucun code PIN dans l'établissement, rien ne change** : la salle s'ouvre au compte connecté.
- L'empreinte dépend du secret du serveur : changer ce secret oblige à redéfinir les codes.

## Limites connues

| Sujet | Suite |
|---|---|
| Agent d'impression : aucun bon ne s'imprime, un écran doit rester ouvert à chaque poste | Modèles d'imprimantes du restaurant pilote (C1, C2) |
| Le compte ouvert sur la tablette garde ses droits hors de la salle : lui donner un rôle limité | Exploitation |
| Une ligne annulée reste sur la commande, à zéro | Voulu ; l'addition ne la reprendra pas (V-L4) |
| Rapport des annulations et des pertes | V-L5 |
