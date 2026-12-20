# 0006 — Paramètres, numérotation, notifications et temps réel (lot 5)

## Choix

- **Paramètres** : définitions dans les manifestes (`Setting`), valeurs en base. La plus proche
  gagne (établissement, organisation, plateforme, défaut), un verrou s'impose aux niveaux
  inférieurs. Une règle de sécurité (`stricter`) se durcit, jamais ne s'assouplit : refus à
  l'écriture et, si la plateforme durcit après coup, la valeur la plus stricte s'applique à la
  lecture. Un secret est chiffré (même clé que la double authentification), masqué à l'écran
  et dans l'audit.
- **Valeurs de la plateforme** : table `core_platformsetting`, sans organisation ni RLS
  puisqu'elle ne contient aucune donnée cliente. Commande `parametre_plateforme` en attendant
  la console du lot 6.
- **Paramètre appliqué** : `security.password_min_length` vaut, pour une personne, le plus strict
  de ses organisations. Les autres paramètres de sécurité sont lus mais pas encore appliqués :
  l'identité et la session sont communes à toutes les organisations d'une personne.
- **Numérotation** : un compteur par établissement, type de pièce et exercice (début d'exercice
  de l'entité juridique). Le numéro se prend dans la transaction de la pièce, compteur
  verrouillé : une annulation le rend, une pièce fiscale reste sans trou. Le format d'une pièce
  fiscale ne change plus une fois l'exercice entamé. La date d'exploitation tient compte du
  fuseau et de l'heure de bascule (RG-ETB-09).
- **Notifications** : rattachées à une adhésion, donc à une organisation ; le texte est traduit à
  l'écran à partir d'un code et de paramètres. Attribution et retrait de rôle les déclenchent.
- **Temps réel** : `/ws/v1/events?organisation=<id>`, une connexion par onglet, session Django
  et contrôle d'origine. Le serveur choisit les groupes (organisation, personne), tous préfixés
  par l'organisation. L'accès est revérifié à chaque message : une personne suspendue reçoit
  `access.revoked` puis la fermeture (code 4403) et l'écran revient à l'accueil. Les messages ne
  portent aucune donnée : l'écran recharge par l'API, qui revérifie les droits.
- **Table d'envoi** : l'événement est écrit avec l'action ; une tâche Celery le diffuse après
  validation. Une action annulée n'émet rien. Les événements envoyés sont purgés après un jour.

## Mesures

- Test automatique : un changement de droit atteint une connexion ouverte en moins de 5 s.
- Navigateur (serveur de développement) : 620 ms entre la désactivation d'un module dans un
  onglet et la disparition de son menu dans un autre, sans rechargement.

## Reste à faire

| Sujet | Lot |
|---|---|
| Tâche périodique qui rediffuse les événements restés en attente (worker arrêté) | 6 |
| Appliquer délai de session et tentatives de connexion par organisation | 6 |
| Notifications par e-mail, préférences | à planifier |
| Journal d'audit à l'écran (E27) et export | 6 |
| Mes sessions (E08), révocation à distance | 6 |
