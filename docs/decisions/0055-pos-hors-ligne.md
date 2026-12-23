# 0055 — Point de vente : mode hors ligne (lot V-L9)

Spécifications du POS, section 9 et parties 10.6, 14.2, 14.5 (EF-POS-35, RG-HLI-01 à 06).

## Ce qui marche sans réseau

- **Sur un terminal déclaré seulement**, et sur les commandes ouvertes depuis lui : ouvrir (table, comptoir, à
  emporter), saisir, composer un menu, envoyer, encaisser en espèces. Celles des autres se consultent si
  elles ont été vues ici, sans se modifier.
- **Attendent le réseau** : carte et mobile money, chambre, remise, partage, annulation d'une ligne envoyée,
  remboursement, ouverture et fermeture de caisse, réservations, autres points de vente.
- **Encaisser en espèces est interdit par défaut** (`pos.offline_cash`). Est-ce permis par la loi ? C'est au
  comptable de le dire ; rien n'est supposé. Il faut aussi des prix taxes comprises, et la caisse de la personne
  ouverte avant la coupure. L'addition se règle entière.
- **12 heures au plus** (`pos.offline_max_hours`, 1 à 72) ; ensuite l'appareil ne fait plus qu'envoyer.
- Sans réseau, aucun poste ne reçoit la commande : l'appareil montre **un bon à annoncer ou à imprimer**. Au
  retour, l'écran de préparation affiche « Saisi hors ligne à… : peut-être déjà préparé ».

## Reçu provisoire

- Référence `P-<terminal>-<jour>-<rang>`, jamais un numéro de facture ; le reçu dit qu'il n'en est pas une.
- **La facture naît au retour**, avec un numéro de la suite, sa vraie date d'émission et cette référence, reprise
  sur le ticket, le PDF et une facture refaite. La journée d'exploitation est celle de la saisie.

## Retour du réseau

- **Chaque geste a son identifiant** : renvoyé, il ne compte qu'une fois. Ils partent dans l'ordre, par paquets
  de 20, sous la clé du terminal ; la personne de chaque geste est vérifiée à part, elle doit avoir utilisé ce
  terminal.
- **L'heure de l'appareil n'est pas crue** : son écart avec le serveur, mesuré à l'envoi, corrige chaque saisie.
- **Une vente faite n'est pas refusée.** Table occupée, article épuisé ou retiré, prix changé, compte suspendu,
  arrivée tardive : l'opération s'applique et un avis le signale. Le prix du terminal est gardé.
- **Ce qui toucherait à l'argent de travers est bloqué** : montant différent de l'addition, taux changé, caisse
  absente. Les gestes suivants de la même commande attendent avec lui.
- **Un responsable décide** (E106, `sync_conflict.resolve` : Directeur, Chef de salle) : pris en compte, rejouer,
  ou écarter avec un motif. Le contenu reçu ne se modifie jamais ; la décision va au journal.
- Une caisse déjà fermée ne se rouvre pas : la recette va sur la caisse ouverte, au jour ouvert, « en retard ».

## Garde-fous

- **Une caisse ne ferme pas** tant qu'un terminal a annoncé une file ou qu'un encaissement est bloqué
  (`SYNCHRONISATION_REQUISE`).
- **Un terminal ne se révoque pas** avec une file, sauf motif écrit, au journal (`FILE_NON_VIDE`).
- Révoqué, l'appareil **efface tout** à sa première connexion, file comprise.
- **L'appareil ne garde aucune liste de clients**, ni téléphone des commandes venues du serveur, ni réservation.
- **Code PIN sans réseau** : seulement pour qui a déjà ouvert ce terminal en ligne dans cet onglet, depuis moins de
  12 heures. Ni le code ni le jeton ne sont gardés, seulement de quoi vérifier (PBKDF2). Cinq erreurs
  effacent la personne. Au retour du réseau, le code est redemandé.

## Dans l'interface

- `api/client.ts` accepte une **passerelle** ; le point de vente y branche `features/pos/offline`. Les écrans
  appellent les mêmes routes : hors ligne, c'est l'appareil qui répond. Sans terminal déclaré, rien ne change.
- `public/sw.js` rouvre l'application sans réseau (HTTPS ou localhost). Il ne garde que ses fichiers, jamais l'API.
- Les requêtes partent même si le navigateur se dit hors ligne (`api/queries.ts`) : partout, une panne
  s'affiche au lieu de mettre l'écran en attente.

## Limites connues

- Les prix sont ceux de la dernière relecture (toutes les cinq minutes en ligne).
- Le serveur ne peut pas deviner la file d'un terminal qui n'a pas encore donné signe de vie.
- Un code à quatre chiffres se devine sur un appareil volé et ouvert : d'où sa disparition avec l'onglet.
- Vider les données du navigateur avant l'envoi perd la file.
