# 0081 — Maintenance : téléphone du technicien, temps, photos et hors ligne (lot MT-L2)

Spécifications Maintenance, Blanchisserie et Événements, écran E182, sections 13.4 et 16.3.

## Écran « Mes ordres » (`/mes-ordres`)

- Les ordres confiés à la personne ou à son équipe : en cours, à faire aujourd'hui, en attente, à venir, terminés depuis 12 heures.
- Sur un ordre, **un geste principal en bas de l'écran**, qui change avec l'état : commencer, reprendre, terminer. La photo est
  proposée avant le compte rendu.
- La fiche complète (`/ordres-de-travail/:id`) reste l'écran du responsable, et celui où l'on corrige un temps. Elle demande le réseau.

## Sans réseau

- **Tout geste s'écrit d'abord sur le téléphone**, avec ou sans réseau, puis part : commencer, mettre en pause, cocher, terminer,
  photographier. L'écran montre la dernière copie du serveur, plus les gestes en attente.
- **Chaque geste a son identifiant** (`maintenance_gesture`) : renvoyé, il ne compte qu'une fois. Les gestes partent un par un, dans l'ordre.
- **L'heure du téléphone est gardée et marquée**, mais son horloge n'est pas crue : seul compte le temps écoulé entre le geste et
  l'envoi. Un geste arrivé en moins d'une minute prend l'heure du serveur, sans marque.
- Un temps ne commence ni avant la création de l'ordre, ni pendant un temps déjà compté. Une pause reçue en retard n'arrête pas,
  à l'heure de la pause, le temps d'un collègue qui a commencé après.
- **Un geste refusé n'inscrit rien et reste sur le téléphone**, avec la raison et le texte saisi : la personne le renvoie ou y renonce.
  Les gestes suivants du même ordre attendent avec lui ; ceux des autres ordres passent.
- Pas de terminal à déclarer, contrairement au point de vente (0055) : aucun argent n'est en jeu, et chaque geste passe par les mêmes
  contrôles qu'en ligne.

## Ce que garde le téléphone

- Les ordres et la file dans `localStorage`, les photos en attente dans IndexedDB, rangés par personne et par établissement. Un autre
  compte ne voit ni n'envoie les gestes de la personne précédente.
- La déconnexion efface les ordres gardés, pas les gestes en attente : ils partent quand la même personne se reconnecte.
- L'application se rouvre sans réseau pendant un jour après la dernière connexion (0055). Il faut HTTPS.

## Limites de ce lot

- **Signaler une panne demande encore le réseau.** Les photos de la demande se voient seulement en ligne.
- Un navigateur peut effacer ce qu'il garde si le téléphone manque de place, ou si la personne vide ses données ; Nodinno lui demande de
  n'en rien faire, sans garantie.
- Les gestes partent quand Nodinno est ouvert, pas en arrière-plan.
- Chambre occupée et « ne pas déranger » (RG-ODT-08) viendront avec l'hébergement, en MT-L3.
