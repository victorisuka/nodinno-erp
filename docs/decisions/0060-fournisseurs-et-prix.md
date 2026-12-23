# 0060 — Achats : fournisseurs, articles fournis et prix convenus (lot A-L1)

Spécifications Achats, section 3. Suite de la décision 0059.

## Fournisseur

- **Une fiche pour l'organisation, un choix par établissement.** Chacun ouvre les fournisseurs qu'il utilise ;
  modifier une fiche demande de l'utiliser. Bloquer, archiver, fusionner ou poser un prix de groupe demande le
  droit dans **tous** les établissements qui l'utilisent, puisque tous en subissent l'effet.
- Un doublon (nom sans la forme juridique, identifiant fiscal, téléphone, e-mail) est signalé dans toute
  l'organisation ; la personne peut créer quand même.
- Jamais supprimé : bloqué (motif obligatoire, factures en attente au choix), archivé ou fusionné.
- La fusion déplace contacts, articles, prix et documents. Un article vendu par les deux garde ses prix sur
  l'ancienne fiche. Les coordonnées bancaires ne suivent pas : elles se valident à nouveau.
- Le module active le Socle (`bills=True`), dont il lit les devises, même dans un établissement qui ne vend pas.

## Coordonnées bancaires

Chiffrées, seuls les quatre derniers caractères s'affichent. L'un propose, **un autre** valide : contrôlé par le
service et par la base. Ancienne valeur gardée, consultation journalisée, jamais le numéro dans le journal.
Rôles modèles : le Comptable propose, le Directeur valide.

## Articles et prix

- Une ligne lie un fournisseur à un article du Stock ; comme l'article, elle appartient à un établissement.
- Prix par unité d'achat, daté, à partir d'une quantité. Proposition : prix de l'établissement, sinon du groupe,
  au plus haut palier atteint. Le dernier prix reçu s'ajoutera avec les réceptions (A-L4).
- **Prix de groupe** : le même article n'a pas de fiche commune entre établissements ; il est reconnu par son
  code, son unité et un conditionnement identique.
- Un nouveau prix arrête la veille le prix sans fin en cours ; tout autre chevauchement est refusé, aussi par la
  base (contrainte d'exclusion). Un conditionnement ne change pas sous un prix en cours.
- Sans `supplier_price.view`, le serveur renvoie les articles sans aucun prix.
- L'unité de stock d'un article vendu par un fournisseur ne change plus ; il s'archive quand même.

## Import

CSV, 500 lignes au plus. La simulation passe par la vraie création, puis annule tout : elle ne peut pas dire autre
chose que l'import. Les doublons et les erreurs ne sont jamais créés. La lecture du CSV est commune avec les
relevés bancaires (`core/services/csv_files.py`).

## Limites

Pas d'antivirus dans le projet : un document déposé est un PDF ou une photo, redessinée, et toujours téléchargé,
jamais ouvert dans la page. L'import ne reprend ni articles ni prix.
