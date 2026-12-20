# 0002 – Tenant et isolation (CORE, lot 1)

Date : 20 décembre 2026

## Validé par le porteur du projet

Les décisions D1 à D10 des spécifications CORE. Les points ouverts 14.4 restent ouverts.

## Ajustements aux spécifications, à reporter dans le document

- Lot 1 : utilisateur et adhésion minimaux, sans lesquels l'accès croisé n'est pas testable.
- Lot 3 : la liste des rôles attribuables sera accessible avec `role.assign`, pour qu'un
  Directeur puisse créer un utilisateur (`role.view` a une portée organisation, RG-ROL-05).

## Règles pour toute nouvelle table cliente

1. Hériter de `TenantModel` et ajouter la contrainte unique `(organisation, id)`.
2. Ajouter par migration SQL : RLS forcée, politiques, `organisation_id` figé.
3. Entre tables clientes, clé étrangère composée sur `(organisation_id, id)`. La première
   arrivera avec les établissements.

## Règles pour toute nouvelle route cliente

Hériter de `TenantAPIView` et l'inscrire dans `test_cross_access.py`.

## Reporté

- Lot 2 : politiques RLS sur les tables d'identité (`core_user`), lues avant de connaître
  l'organisation. Connexion, second facteur, invitations.
- Lot 3 : permissions. D'ici là les routes sont en lecture seule et ouvertes à tout membre
  actif ; les écritures n'existent que dans les services.
- RG-ENT-03 (archivage d'une entité rattachée à un établissement actif) : lot 4.
- Partition mensuelle du journal d'audit : à faire avant la mise en production.
- Préfixe d'organisation des clés Redis : avec le premier cache métier.
