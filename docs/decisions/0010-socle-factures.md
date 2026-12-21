# 0010 — Socle partagé, lot L3 : factures, numérotation, PDF et modèles

## Cycle de vie

- **Brouillon** : sans numéro, modifiable et supprimable ; les taxes sont recalculées à chaque
  enregistrement. Supprimer un brouillon ne consomme aucun numéro.
- **Émission** : une seule transaction attribue le numéro (compteur verrouillé de CORE),
  recalcule les taxes à la date d'émission, fige le taux de change vers la devise principale,
  copie la fiche client et les mentions légales de l'entité, fixe l'échéance (délai du client,
  sinon paramètre `socle.payment_days`, 30 jours par défaut) et la version du modèle.
  Si quoi que ce soit échoue, rien n'est enregistré et aucun numéro n'est consommé.
- **Après émission** : la facture est immuable. Seules les notes internes restent modifiables.
  Une erreur se corrige par un avoir (lot L4). L'immuabilité est garantie deux fois : par le
  service et par des déclencheurs PostgreSQL sur la facture, ses lignes et leurs taxes.
- « En retard » n'est pas un état mais un calcul (échéance dépassée, facture non soldée).

## Numérotation

- Format de CORE : `FAC-<code établissement>-<exercice>-000001`, une série par établissement,
  type de pièce et exercice. Un essai de 20 émissions simultanées donne 20 numéros consécutifs.
- Un rapport de continuité (écran Factures) indique, par série, le premier et le dernier
  numéro et les numéros manquants.
- **Antidatage** : permission `invoice.backdate` (comptable), motif obligatoire, date jamais
  future et jamais antérieure à la dernière pièce de la série (ordre chronologique).
- La devise principale d'un établissement ne peut plus changer après la première pièce.

## Remises (décisions A3 et A4)

- Le plafond de remise vient de la limite de la permission `invoice.discount`.
- Au-delà, l'émission est refusée ; l'utilisateur demande une approbation. Un autre
  responsable l'accorde ou la refuse (le demandeur ne peut jamais approuver sa propre demande).
  L'approbation couvre la remise demandée, pas une remise plus forte saisie ensuite.

## PDF et fichiers (décisions A5 et A6)

- PDF produit par ReportLab, en tâche de fond après l'émission ; produit une seule fois puis
  conservé, jamais régénéré. Fichier chiffré sur disque (`DJANGO_FILE_STORAGE_ROOT`,
  `backend/var/files` par défaut), empreinte SHA-256 vérifiée à chaque lecture.
- Modèles de documents par entité juridique : chaque publication crée une nouvelle version,
  avec un aperçu PDF sur des données d'exemple. Les mentions légales ne peuvent pas être retirées.

## Certification

- Prévue mais non branchée : statut « non requise » tant qu'aucun adaptateur n'est configuré
  (`CERTIFICATION_ADAPTER`). Le format exigé en RDC (facture normalisée) reste à confirmer
  avec le comptable ; l'émission est déjà prête à appeler un adaptateur avant de valider.

## Points ouverts

- Facture normalisée et certification en RDC, durée légale de conservation : à confirmer.
- Encaissements : lot L4 (décision 0011) ; avoirs et annulation : lot L5.
