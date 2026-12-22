# 0019 — Retrait du module fictif « demo »

## Contexte

Le module `demo` (décision 0005) prouvait, avant tout vrai module, l'activation, la lecture
seule, la désactivation bloquée par des opérations en cours, la conservation des données,
les paramètres d'un module (dont un secret) et la numérotation. Le PMS fait maintenant tout
cela pour de vrai ; la décision B7 (0016) prévoyait son retrait après le lot P-L3.

## Choix

- L'application `apps/demo`, sa route `/api/v1/demo/`, son écran `/demo` et ses textes sont
  supprimés. Il n'a jamais été en production : retirer ses codes ne contredit pas la règle
  « un code publié ne change plus ».
- Les tests du CORE s'appuient sur le PMS : désactivation bloquée par une réservation à
  venir, données retrouvées après réactivation, paramètres qui suivent le module
  (`pms.check_in_time`), numérotation (`reservation`), fin de souscription.
- Le PMS déclare `blockers` : séjours en cours et réservations à venir empêchent sa
  désactivation et la fermeture de l'établissement (RG-MOD-04).
- Le type de paramètre « secret » reste testé avec un paramètre déclaré pour l'essai : aucun
  module livré n'en a encore.
- Migration `core.0019_retirer_module_demo` pour les bases existantes : elle efface, par
  organisation (RLS forcée), abonnements, activations, permissions des rôles, paramètres et
  numérotations `demo`, puis la table `demo_note` et l'historique de ses migrations. Le CORE
  n'importe toujours aucun module : seuls des codes en texte sont touchés.
