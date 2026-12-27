# 0095 — Ressources humaines : salariés, services, affectations et données protégées (lot HR-L1)

Spécifications Ressources humaines, sections 3.1, 3.2, 3.6, 10, 12, 13 et 15.3 ; choix R1 à R10 validés par le porteur du projet.

## Choix généraux du module (R1 à R10)

| Réf. | Choix |
|---|---|
| R1 | Le profil social est créé **vide au lot HR-L2** ; les valeurs relevées pour la RDC se proposent avec leur source, inactives jusqu'à la validation du responsable RH |
| R2 | Aucun nombre de jours de congé par défaut : les compteurs ne s'ouvrent pas sans lui |
| R3 | Seuils d'heures supplémentaires par jour et par semaine réglables ; aucun taux actif par défaut |
| R4 | La portée « équipe » d'un chef est traitée dans HR ; le CORE ne change pas |
| R5 | Les services RH sont distincts de ceux des Achats et de la Comptabilité |
| R6 | Un certificat médical se note « reçu », avec sa date ; son fichier attend un avis juridique |
| R7 | Fichiers reçus : PDF et photos seulement, sans antivirus |
| R8 | Données privées et de paiement : tables à part, chiffrées, chaque consultation journalisée |
| R9 | Pointage par téléphone reporté |
| R10 | Export de paie générique (CSV, Excel) avec une table de correspondance |

## Dossier

- Le salarié appartient à l'organisation. Son dossier naît avec sa **première affectation** : personne n'existe sans service ni fonction.
- Le matricule est donné par l'ERP (`S00001`) ou saisi ; il ne change plus (déclencheur) et ne resert jamais.
- Un homonyme est montré avant la création, sauf si les deux dates de naissance sont connues et différentes. On peut passer outre.
- On archive, on n'efface pas : aucune suppression n'existe. Un salarié réembauché rouvre son dossier et garde son matricule.
- Archiver demande que la personne ne travaille plus, ne dirige plus de service et n'attende aucun changement de compte.

## Affectations

- Un service, une fonction, une période. La base refuse deux affectations principales le même jour (contrainte d'exclusion).
- Une nouvelle principale termine la veille celle qui était sans fin. Un changement de service est une nouvelle affectation.
- Elles se rattachent au salarié ; le contrat s'y ajoutera au lot HR-L2.

## Qui voit quoi (10.2)

- `employee.view` seule : les services que la personne dirige, par son compte lié à son dossier. Sans service, rien.
- `employee.view_all` (ajoutée aux codes des spécifications) : tout l'établissement où le droit est donné.
- **Le dossier suit la personne** : un établissement ne voit plus celui qui travaille ailleurs ; le dernier le garde après un départ.
- Un chef lit le nom, la photo, la fonction, le service et le téléphone ; ni compte lié, ni affectation dans un autre service.
- Hors de cette portée, le serveur répond « introuvable », pas « interdit ».

## Données protégées (10.3, 15.3)

- Données privées : un seul bloc chiffré, masqué à l'écran jusqu'à un geste. Le journal dit qui a lu quel dossier, et quels champs ont
  changé, jamais une valeur. Religion, opinion, syndicat et santé n'ont pas de champ, et l'écran demande de ne pas les noter.
- Compte bancaire ou mobile : l'un propose (`employee.edit_bank`), un autre accorde (`employee.approve_bank`), dès le premier compte.
  Ni l'auteur ni le salarié payé ne peuvent accorder. Le salarié est averti **dès la demande**, puis à l'accord, s'il a un compte.
- `employee.view_bank` lit un compte en clair. C'est une « personne désignée » : **aucun rôle modèle ne la reçoit**. Qui accorde lit
  seulement ce qui attend son accord.
- Un accès du support Nodinno est refusé sur ces routes, même avec écriture.

## Compte de la personne (EF-HR-02)

- Un compte se lie à un seul salarié. HR y écrit le matricule et la fonction ; il ne donne aucun rôle.
- L'invitation par e-mail demande aussi `user.create`, un droit du CORE.

## Rôles modèles

- « Responsable RH » (`responsable_rh`) et « Chef de service » (`chef_de_service`), nouveaux. Le Directeur voit l'annuaire et accorde un
  compte de paiement, sans les données privées. `TEMPLATE_VERSION` 62.

## À trancher avant d'enregistrer de vrais salariés

- Durée de conservation des dossiers : l'anonymisation attend cette durée.
- Hébergement hors de la RDC et déclaration du traitement ; certificat médical ; convention collective. Conseil juridique local.

## Limites

- Une affectation future ne change la fonction affichée dans les utilisateurs qu'à la prochaine écriture dans le dossier.
- Le détail privé n'est pas encore consultable par le salarié lui-même : « Mon espace » vient au lot HR-L3.
- `hr.employee_hired` et `hr.employee_departed` se publieront avec les contrats (HR-L2) et les départs (HR-L8).
