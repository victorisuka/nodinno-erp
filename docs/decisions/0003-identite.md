# 0003 – Identité (CORE, lot 2)

Date : 20 décembre 2026

## Choix

- Tables d'identité sous RLS. Avant que la personne soit connue, une ligne n'est lisible qu'avec sa
  valeur exacte (e-mail, code d'organisation, empreinte de jeton), posée par `context.lookup`.
- Le verrouillage temporaire est porté par `locked_until`, sans changer le statut du compte.
- Seules les empreintes des jetons et des codes de secours sont conservées ; le secret TOTP est
  chiffré avec `DJANGO_FIELD_ENCRYPTION_KEY`.
- Une invitation acceptée par une identité existante ne change jamais son mot de passe.

## Reporté

- Lot 3 : routes d'administration des utilisateurs (`/users`). D'ici là, la création passe par les
  commandes `creer_organisation` et `creer_utilisateur`, qui exigent un accès au serveur.
- Lot 3 : double authentification obligatoire des administrateurs (RG-USR-09), dernier
  administrateur (RG-USR-06), suspension et révocation d'adhésion.
- Lot 5 : fermeture en direct des écrans ouverts ; notifications.
- Écran « Mes sessions » (E08, priorité 2) et routes `/me/sessions` ; `/me/context`.
- Réinitialisation d'une double authentification perdue par un administrateur.
- Mots de passe compromis : seule la liste des mots de passe courants de Django est contrôlée.
  EN-SEC-02 demande une liste de mots de passe compromis, à choisir.
- Derrière un proxy, régler `NUM_PROXIES` pour que la limite par adresse IP reste juste.
