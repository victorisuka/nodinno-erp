# 0001 – Fondations techniques (phase 0)

Date : 20 décembre 2026

## Choix

- Python 3.15, Django 6.1, PostgreSQL 19, Redis 8, Node 26.
- Modèle utilisateur propre (`core.User`) dès la première migration.
- L'application se connecte avec un rôle PostgreSQL sans `BYPASSRLS`, pour que la RLS s'applique.
- TypeScript reste en 5.x : `openapi-typescript` n'accepte pas encore la 7.
- `AUTOBAHN_USE_NVX=0` à l'installation : l'extension native d'`autobahn` (via Daphne) ne
  compile pas ici.

## À faire avec le CORE

- Tests d'accès croisé entre organisations et politiques RLS (aucune organisation n'existe encore).
- Contrôle des imports entre modules (aucun module métier n'existe encore).

## Reste de la phase 0

- Protection de la branche `main` sur le dépôt distant.
- Environnements de recette et de production, sauvegardes et test de restauration
  (hébergement à choisir).
