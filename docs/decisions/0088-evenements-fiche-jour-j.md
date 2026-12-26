# 0088 — Événements : fiche d'exécution et jour J (lot EV-L4)

Spécifications Maintenance, Blanchisserie et Événements, sections 10.1, 10.6, 12.6, 16.1, 16.3 et 16.5.

## Ce qui se copie, ce qui se saisit

- Personnes, espaces, matériel et prestations viennent du devis accepté et des créneaux. Ils se **copient à la diffusion**
  (`events_sheet.facts`) : on ne les ressaisit pas, et la version lue par une équipe reste celle qu'elle a lue.
- Le déroulé, les consignes et les allergies se saisissent. Le premier brouillon propose montage, accueil, fin et démontage.
- Une fiche ne porte **aucun prix**. Total, reçu et reste s'affichent à part, seulement avec `event.bill`.

## Versions

- Un seul brouillon et une seule version diffusée par dossier. Une version diffusée est figée par la base ; seul le texte d'une ligne
  peut s'effacer (données personnelles).
- La fiche se prépare dès l'accord du client et se diffuse une fois l'événement confirmé.
- Quand le dossier change après la diffusion, l'auteur de la fiche et le commercial l'apprennent une fois ; rien ne part aux équipes
  tant qu'une personne n'a pas diffusé la version suivante.

## Équipes et lecture

- Quatre équipes par établissement : salle, cuisine, technique, hébergement. Les règles de lecture sont dans le code
  (`sheets.FAMILY_TEAMS`). Leurs membres sont choisis parmi les personnes qui ont `event_sheet.view`.
- Une personne ne lit que les parties de ses équipes ; `event_sheet.edit` ou `event_sheet.execute` donne toute la fiche.
- **Seules les équipes dont la partie change** sont prévenues et confirment à nouveau (RG-EXE-05). Le nombre garanti figure dans chaque
  partie : il concerne toutes les équipes qui en ont une. Une équipe a confirmé dès qu'un de ses membres l'a fait.
- La salle a toujours sa partie. Une autre équipe n'est concernée que par une prestation, du matériel, une allergie ou une ligne à son
  nom : une étape ou une consigne « à toutes » ne suffit pas à lui envoyer une fiche.
- Les changements montrés partent de la dernière version que l'équipe a confirmée, pas de la précédente.

## Allergies

- Une allergie est une donnée de santé : montrée en premier (RG-EXE-04), seulement à la cuisine et à la salle (et à qui prépare ou conduit
  l'événement), avec un nombre de personnes, sans nom. Elle n'entre ni dans le journal d'audit, ni dans une notification, ni dans un
  événement métier.
- Son texte s'efface après `events.allergy_days` jours (30, **valeur à confirmer** par le client pilote). L'anonymisation d'un client efface
  tous les textes libres de ses fiches.

## Jour J

- `en_cours` s'ajoute aux états du dossier. L'événement commence au plus tôt à sa date ; ses créneaux et son devis ne changent plus.
- Une prolongation retient l'espace plus longtemps si l'occupation suivante, montage compris, le permet. Elle ne facture rien d'elle-même.
- Une consommation se note depuis les prestations du catalogue, à leur prix habituel, que la personne ne voit pas : elle devient un
  supplément du compte.
- Du matériel réservé doit être noté rendu avant la facture (`MATERIEL_NON_RENDU`).

## Droits

- `event_sheet.edit` : Directeur, Commercial, Responsable de banquet. `event_sheet.execute` : Directeur, Responsable de banquet.
  `event_sheet.view` : aussi Réceptionniste, Serveur, Chef de salle, Cuisine, Technicien, Responsable technique, Gouvernante.
- Nouveau rôle modèle « Responsable de banquet » : la fiche et le jour J, ni dossier ni montant. Rôles modèles en version 57.

## Limites de ce lot

- Pas de saisie hors ligne : le jour J demande le réseau. La partie de chaque équipe s'imprime.
- Les équipes ne sont pas reliées aux plannings du personnel.
- Bloc de chambres : EV-L5. Additions du point de vente et bilan : EV-L6.
