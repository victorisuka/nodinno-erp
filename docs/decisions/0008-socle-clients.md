# 0008 — Socle partagé : décisions A1 à A7 et lot L1 (clients)

Spécifications : `docs/specs/nodinno-erp-socle-specifications.docx`. Décisions S1 à S9 du
document reprises telles quelles.

## Décisions validées avant le développement

| Réf. | Décision |
|---|---|
| A1 | Codes en anglais, comme le CORE : `/api/v1/socle/customers`, `customer.view`… L'interface reste en français. Correspondance ci-dessous. |
| A2 | Une permission donnée sur une entité juridique vaut pour tous ses établissements (pas de nouvelle portée pour l'instant). |
| A3 | Les plafonds de remise utilisent le plafond de permission du CORE (`invoice.discount`), pas une permission par niveau. |
| A4 | Une « demande d'approbation » commune (remise, remboursement, caisse) : qui saisit n'approuve jamais. Lot L3. |
| A5 | PDF avec ReportLab (pur Python). Lot L3. |
| A6 | PDF et pièces jointes stockés chiffrés dès L3 ; pièces jointes refusées tant qu'aucun antivirus n'est branché. |
| A7 | Clé d'idempotence dès L4 ; le vrai mode hors ligne viendra avec le POS. |

## Correspondance des noms

| Spécification | Code |
|---|---|
| client.lire / creer / modifier | customer.view / create / edit |
| client.donnees_sensibles | customer.sensitive |
| client.fusionner / anonymiser | customer.merge / anonymise |
| /clients, /clients/{id}/archiver… | /api/v1/socle/customers, …/archive, …/reactivate, …/anonymise, …/sensitive |

## Lot L1 : choix

- **Application `apps/socle`**, avec son manifeste. Le socle n'est pas un module du catalogue :
  il est utilisable dans un établissement dès qu'un module qui facture y est actif (PMS, POS,
  Événements, Blanchisserie). Ses routes passent donc par l'en-tête `X-Establishment-Id`, même
  si un client appartient à toute l'organisation (S1). Le CORE n'importe jamais le socle (test).
- **Numéro client** `C000001`, compteur par organisation verrouillé dans la transaction ; jamais
  réutilisé (RG-CLI-01).
- **Téléphone** normalisé au format international avec la bibliothèque `phonenumbers` ; un numéro
  local prend l'indicatif du pays de l'organisation (`0812345678` → `+243812345678`).
- **Recherche** sans accents, majuscules ni espaces, sur le nom, le téléphone, l'e-mail, le
  numéro client et le numéro de pièce. Ce dernier n'est jamais indexé en clair : une empreinte
  HMAC le retrouve.
- **Doublons** : même téléphone ou e-mail à la création ; même pièce, ou même nom et date de
  naissance, à la saisie des données sensibles. C'est un avertissement : la fiche proche est
  proposée, « Créer quand même » reste possible (RG-CLI-10).
- **Données sensibles** (pièce, date de naissance, nationalité) hors de la fiche, lues à la
  demande avec `customer.sensitive` ; chaque lecture et écriture est auditée sans les valeurs.
  Numéro de pièce chiffré. Le scan de la pièce attend le stockage de fichiers (L3).
- **Anonymisation** irréversible : identité, coordonnées, adresses et pièces effacées. Les
  raisons qui la bloquent (solde dû, séjour en cours) s'ajouteront avec L4 et le PMS.
- **Client de passage** : une fiche par établissement, sans donnée sensible ni crédit, jamais
  archivée ni anonymisée (RG-CLI-07).
- **Rôles modèles, version 2** : Réceptionniste et Directeur reçoivent les permissions clients,
  Comptable la consultation, Serveur la création. `manage.py mettre_a_jour_roles_modeles`
  l'applique aux rôles qu'un client n'a pas modifiés (RG-PER-04).
- **Interface de service** (S7) : `find_or_create`, `walk_in`, `search`, `resolve` dans
  `apps/socle/services/customers.py`.

## Reste à faire dans le Socle

| Sujet | Lot |
|---|---|
| Fusion de clients (E42) et événements `client.cree`, `client.fusionne` | L7 |
| Scan de la pièce d'identité | L3 (stockage de fichiers) |
| Blocage de l'anonymisation par solde dû | L4 |
| Devises, taux de change, taxes datées | L2 (pays de lancement à confirmer) |
