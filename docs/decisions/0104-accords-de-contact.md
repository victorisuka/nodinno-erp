# 0104 — Relation client : accords de contact (lot CRM-L1)

Spécifications CRM, sections 2.2, 5, 13.2, 13.4 et 15. Premier lot du module : rien ne part encore au client à des fins commerciales, mais la règle qui l'autorisera est en place.

## Les dix précisions validées avant le module

1. L'historique d'un client se reconstruit par les services des modules actifs, jamais par leurs tables.
2. La fusion et l'anonymisation d'une fiche se traitent dans la même transaction que le Socle.
3. Les noms d'événements déjà publiés ne changent pas.
4. Un contact est cité par une empreinte à clé (HMAC), et non par un simple condensé.
5. Après un retrait, seul le client redonne son accord.
6. Un salarié membre de la fidélité se reconnaît par l'e-mail ou le téléphone de son compte ; un responsable peut déclarer le lien (CRM-L8).
7. **Aucun texte d'accord n'est fourni.** Sans texte publié par l'organisation, aucun accord ne se recueille.
8. Les chiffres de points et de niveaux des spécifications sont des exemples.
9. Le canal SMS reste fermé tant qu'aucun prestataire n'est choisi.
10. Les campagnes par e-mail restent bloquées tant que le domaine d'envoi n'est pas vérifié.

## Ce qu'est un accord

- Une ligne par contact, canal, usage et société : `ConsentEvent`. La base refuse de la modifier ou de l'effacer.
- L'état se lit sur la dernière ligne. Pas de ligne, pas d'accord. Un accord ne suit pas un nouveau numéro.
- `consents.can_contact` est le seul chemin vers un envoi commercial, à appeler juste avant d'écrire. Aucun rôle ne passe outre.
- Un accord vaut `crm.consent_renewal_months` (36), choisi par l'organisation. Jusqu'aux lots suivants, la durée part de la dernière décision, et non de la dernière venue du client.
- Un texte cite une ou plusieurs sociétés ; l'accord vaut pour chacune. On ne cite qu'une société dont on règle le CRM d'un hôtel.
- Un texte publié est figé. Les anciens accords gardent la version lue. Retiré, il ne laisse pas revenir le précédent.

## Recueil

- Tablette : écran entier, sans nom ni fiche, Oui et Non de même taille, rien de choisi d'avance.
- Fiche signée : le fichier est obligatoire, et chaque lecture est journalisée.
- Téléphone : une confirmation part au client avec un lien de retrait ; sans adresse e-mail, ce mode est refusé.
- Pré-enregistrement : la réponse vaut tout de suite, sans attendre la vérification de la fiche. Si le texte a changé entre-temps, la réponse est laissée et la fiche passe quand même.
- Fiche d'enregistrement du PMS : les cases s'impriment vides, avec le texte publié.
- Une réservation peut passer la question ; elle revient à la visite suivante.
- Un client mineur, archivé ou de passage n'est pas interrogé.
- Plus de 20 clients en une heure pour un même employé : le responsable est averti une fois.

## Retrait et opposition

- Immédiat, sans motif, possible même module inactif. Il vaut pour toutes les sociétés qui avaient l'accord et inscrit le contact dans la liste d'opposition.
- L'opposition vaut pour le contact, donc pour toutes les fiches qui le portent, et contre tout import.
- Elle se lève sur la tablette, ou par le lien reçu **sur ce contact même**. Un lien reçu par e-mail ne lève pas l'opposition d'un téléphone.
- Dire non sans avoir dit oui est un refus, pas une opposition. Dire non après oui est un retrait.

## Centre de préférences

- `/mes-preferences/<jeton>`, en français et en anglais, valable un an. La base ne garde que l'empreinte du jeton.
- La page montre l'hôtel et des contacts masqués. L'ouvrir ne change rien : certains logiciels suivent les liens tout seuls.
- Le lien part à l'adresse du client. L'employé ne le voit jamais.

## Fusion, anonymisation, reprise

- Fusion : si les deux fiches se contredisent, le refus l'emporte, même plus ancien.
- Anonymisation : les contacts passent en opposition avant d'être effacés du Socle ; seule l'empreinte reste. Pour cela, `customers._erase` appelle les modules avant d'effacer les contacts.
- Reprise d'un fichier : simulée d'abord. Chaque ligne exige une date et une origine. Une opposition ou une décision plus récente la fait refuser.

## Droits

- `contact_consent.view`, `contact_consent.create`, `crm_config.manage`. Recueillir donne aussi le droit de lire : le Réceptionniste et le Chef de salle voient donc le journal.
- Rôles modèles nouveaux : Responsable relation client et Chargé de marketing (version 70).

## Reporté

- Accord recueilli par le QR du restaurant : CRM-L7. Question d'adhésion à la fidélité : CRM-L8. Désinscription en un clic dans les campagnes : CRM-L6.

## À valider hors du code

- Textes d'accord, durée d'un accord, garde des fiches signées après une anonymisation, prestataires hors de RDC : conseil juridique local, **avant le premier recueil réel**.
