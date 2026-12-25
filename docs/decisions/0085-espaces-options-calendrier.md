# 0085 — Événements : espaces, options et calendrier (lot EV-L1)

Spécifications Maintenance, Blanchisserie et Événements, sections 8, 9.1, 13.3, 14.1, 15.3 et 16.

## Une salle ne se vend jamais deux fois

- Réserver un espace écrit une ligne par **espace simple** occupé (`events_occupation`), montage et démontage compris. Une réunion
  « A + B » en écrit deux : elle bloque ses moitiés, et chaque moitié la bloque.
- La garantie est dans la base : `EXCLUDE USING gist` sur l'espace et la période, pour les lignes qui bloquent. La fin n'est pas
  comprise : un montage commence à la minute où le démontage précédent finit.
- Avant d'écrire, le service retient tous les espaces et tout le matériel du dossier, toujours dans le même ordre : le refus est
  lisible (`ESPACE_OCCUPE`, avec l'heure et le dossier en cause) et deux dossiers à plusieurs salles ne s'attendent pas l'un l'autre.
- Essai : 50 options simultanées sur une salle et sa réunion, une seule réussit.
- Poser une option sur un dossier retient tous ses créneaux, ou aucun.

## Demande, option, second rang

- Une **demande** ne bloque rien. Une **option** bloque, avec une échéance obligatoire (contrainte en base), au plus tard au début du
  premier créneau. Durée proposée : `events.option_days`, 7 jours.
- À l'échéance, l'espace se libère et le dossier redevient une demande. Une tâche passe chaque minute ; prendre un espace libère aussi
  d'abord les options échues, pour ne pas refuser un client à cause d'une minute de retard.
- Le commercial est prévenu 24 heures avant, une fois.
- Espace déjà pris : on peut accepter le **second rang**. L'option ne bloque pas, garde sa propre échéance, et passe devant quand la
  première tombe, la plus ancienne d'abord.
- Avancer un créneau avant l'échéance raccourcit l'option.

## Capacité, matériel, horaires

- Capacité par espace et disposition, **sans dérogation** (RG-ESP-02), revue aussi quand le nombre attendu change.
- Matériel mobile : on compte ce qui est pris au même instant, pas la somme de la journée (RG-ESP-04).
- Horaires et heure limite de bruit : une information, jamais un refus.
- Un créneau reste sur la date d'exploitation de son début (RG-ESP-05).

## Heures du lieu

- L'API échange `AAAA-MM-JJTHH:MM`, sans fuseau, à l'horloge de l'établissement : l'appareil d'un commercial en voyage ne décale pas
  une réception.

## Noms

- Tables `events_…`, comme les autres modules (choix N7), et non `evt_…`.
- Écrans sous `/banquets` : `/evenements` montre déjà le journal des messages entre modules. L'API garde le préfixe
  `/api/v1/events/` des spécifications ; `/api/v1/events` et `/api/v1/events/<id>` restent au CORE.

## Droits

- `event.view/create/edit` : nouveau rôle modèle « Commercial événementiel » (avec la création des clients) et Directeur.
  `event_space.manage` : administrateur (16.1). Rôles modèles en version 54.

## Limites de ce lot

- États livrés : demande, option, perdu. Les autres viennent avec la confirmation (EV-L3) et le jour J (EV-L4).
- Les prix de location se saisissent mais ne servent pas encore : le devis arrive en EV-L2.
- Aucun prix, aucune capacité, aucun espace n'est créé d'office.
- Travaux dans une salle : le blocage se saisit au calendrier. Un ordre de travail de la maintenance ne bloque pas encore un espace.
- Le journal d'audit garde l'histoire du dossier ; l'écran du dossier ne la montre pas encore.
- Sur le calendrier, tracer un créneau se fait à la souris ; au doigt ou au clavier, on passe par « Nouveau dossier ».
