# 0027 — PMS : confirmation de réservation en PDF et par e-mail (EF-PMS-29)

## Choix

- **Document** (6.2) : produit pour une réservation confirmée, avant l'arrivée. Hôtel,
  client, dates et heures, type de chambre, formule, personnes, prix par nuit, taxes,
  acompte reçu et à verser, conditions d'annulation copiées à la confirmation (RG-RES-05) avec
  leur date limite à l'heure de l'hôtel. La chambre n'est pas promise (P2). Il se déclare « pas
  une facture ».
- **Contenu figé** (`pms_confirmation.content`) : comparé à la réservation, il dit si le
  client a reçu des informations à jour ; l'écran propose de renvoyer. Sans changement, le même
  fichier resert. Chaque envoi garde sa trace et le fichier exact qui est parti.
- **Prix masqués par défaut** pour l'occupant d'un groupe que le responsable paie.
- **Envoi** : mis en file, tenté aussitôt. En cas d'échec, six nouveaux essais espacés de 1
  minute à 16 heures, puis l'état « échec » et une relance à la main. Une tâche par minute
  reprend ce qu'un worker arrêté a laissé. Un serveur muet est abandonné après 20 secondes.
- **Modèle** : nouveau type « confirmation » dans les modèles de documents, par entité
  juridique ; à défaut, seulement la couleur et l'en-tête des factures, pas leurs conditions.
  Les modules passent par `socle/services/documents.letterhead`.
- Aucune permission nouvelle : `reservation.view` pour lire, `reservation.edit` pour envoyer.

## Correctif au passage

- ReportLab interprète le balisage dans les textes. Dans les factures, avoirs et reçus, un
  libellé ou un nom contenant « < » pouvait faire échouer le PDF, et une balise image faire
  lire un fichier du serveur. Tout texte saisi, modèles compris, est désormais échappé : du
  HTML écrit dans un modèle s'imprimera tel quel.

## Limites connues

| Sujet | Suite |
|---|---|
| Document en français seulement, comme les factures | à planifier |
| Une seule confirmation pour tout un groupe | fait : décision 0035 |
| L'envoi reste une action de la réception, pas automatique | conforme à 6.2 (« propose ») |
