# 0097 — Ressources humaines : planning, publication et « Mon espace » (lot HR-L3)

Spécifications Ressources humaines, sections 4, 10.1, 12.3, 14.2 et 16.1. Suite des décisions 0095 et 0096.

## Planning

- Un planning est la semaine d'un service, du lundi au dimanche. Il a au plus un brouillon et une version publiée.
- **Publié, il est figé par la base** (`schedule_frozen`, `shift_frozen`). Un changement ouvre un brouillon copié de la version publiée ;
  sa publication remplace l'ancienne, qui reste lisible. Une version identique ne se publie pas.
- Un créneau appartient au jour où il commence, même s'il finit le lendemain. Sans personne, il est « à pourvoir ».
- Les horaires types appartiennent à l'établissement : une ou deux parties (coupure), une lettre. **Aucun n'est fourni.** Changer un
  horaire type ne change pas les créneaux déjà posés.
- Pour aller vite : copier une semaine, ou répéter un horaire selon un cycle, sur huit semaines au plus. À la copie, le créneau d'une
  personne partie devient « à pourvoir ».

## Contrôles

- **Trois niveaux** : un blocage se corrige toujours ; une alerte se passe outre avec un motif et le droit `shift.override` ; un
  avertissement s'affiche seulement. Codes et motif restent avec le planning et au journal.
- Bloquent : chevauchement (dans tout planning), pas d'affectation, contrat terminé, personne absente, renfort sans accord.
- Alertent : pas de contrat signé, repos insuffisant, aucun repos dans la semaine glissante, seuil d'un journalier dépassé.
- Avertissent : heures au-delà de la durée normale, créneau à pourvoir, besoin non couvert, règle sociale absente.
- **Une règle absente n'est jamais supposée** : l'écran dit que rien n'a été contrôlé, sans empêcher de publier.
- Nouvelles règles du profil social : repos minimal, durée normale de la semaine, jours d'un journalier sur deux mois. Pour la RDC,
  45 heures et 30 jours sont proposés avec leur source secondaire. **Les 11 heures de repos sont une proposition du projet : aucun texte
  n'a été trouvé.** Rien ne vaut avant la validation par le responsable RH.
- Le chevauchement est aussi interdit par la base (`hr_shift_once`). Une publication verrouille les salariés touchés, toujours dans le
  même ordre : l'essai de 50 publications simultanées avait montré un blocage mutuel sans cela.

## Besoins

- Un besoin est un nombre de personnes sur une plage, avec ou sans fonction. La couverture est celle du **moment le moins couvert**.

## Renforts

- Prendre une personne d'un autre service demande l'accord de son chef ; il est acquis si celui qui planifie dirige aussi ce service.
  Changer le créneau redemande l'accord ; refusé, il redevient « à pourvoir ».
- Pour cela, qui prépare un brouillon voit le nom, la fonction et le service des personnes du même établissement, rien d'autre.

## Publication

- Seules les personnes dont les heures changent sont prévenues.
- À moins de `hr.late_change_hours` (48) du créneau, le salarié confirme qu'il a vu. L'écran liste qui n'a pas confirmé, une fois par
  personne, et signale qui n'a pas de compte et doit être prévenu de vive voix. Seul le salarié confirme.
- La feuille PDF porte la version, ou « BROUILLON ». Une absence y est écrite « absent », **sans motif**, comme à l'écran.

## « Mon espace »

- **Aucune permission** : un compte lié à un dossier suffit, même sans rôle ni établissement. Les routes `/hr/me` ne reçoivent jamais
  l'identifiant d'un salarié.
- Le menu paraît pour les comptes qui ont un matricule, quand le module est ouvert quelque part. Le CORE ne lit que le matricule qu'il
  garde déjà ; il n'importe pas le module.
- On y lit : ses créneaux publiés, le planning publié de ses services (noms et heures), ses contrats signés, son salaire (masqué,
  affichage noté), ses pièces, ses données privées (lecture notée), la fin de son numéro de compte.
- En lecture seule du module, l'espace se lit encore. Une correction se demande au service RH.

## Droits

- `shift.view/plan/publish/override`. Responsable RH et chef de service : les quatre, le chef dans ses services seulement.
  Directeur : voir, publier et passer outre. `TEMPLATE_VERSION` 64.

## À trancher

- Repos minimal légal en RDC, durée normale de la semaine et seuil des journaliers : à vérifier par un conseil juridique local.

## Limites

- Congés et absences viennent avec HR-L4, le pointage avec HR-L5. D'ici là, seule la suspension du contrat rend absent.
- Les jours fériés ne sont pas connus. Les compétences exigées par un poste viennent avec HR-L8.
- Les échanges entre salariés et les besoins calculés depuis l'occupation viennent avec HR-L9.
- Un contrat qui se termine après la publication ne libère pas seul les créneaux : la prochaine version le bloque.
