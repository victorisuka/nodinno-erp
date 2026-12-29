# 0110 — Relation client : SMS, messages automatiques, questionnaires et avis (lot CRM-L7)

Spécifications CRM, sections 7.4, 7.5 et 9.

## SMS

- **Le canal reste fermé tant qu'aucun prestataire n'est choisi** (`SMS_PROVIDER` vide). La valeur `simulation` écrit le SMS dans la console et ne sert qu'avec `DEBUG` : en service, elle perdrait les messages. Un vrai prestataire s'ajoute dans `core/services/sms.PROVIDERS` ; ses retours, dans l'adaptateur du webhook.
- Un SMS est un seul bloc de texte. Le nom de l'hôtel et le moyen d'arrêt s'ajoutent toujours : « STOP au … » si un numéro reçoit les réponses (`crm.sms_stop_number`), sinon le lien personnel.
- Les parties se comptent personne par personne (160/153 caractères, ou 70/67 hors de l'alphabet GSM). L'écran nomme les lettres en cause. Le **nom de l'hôtel** ajouté au SMS perd ses accents absents de cet alphabet : l'auteur ne pourrait pas les retirer, et ils doubleraient le prix de chaque SMS. Le texte de l'auteur n'est jamais changé.
- `crm.sms_price` à zéro veut dire prix inconnu : aucun coût n'est affiché. Le bilan garde le prix du lancement.
- STOP, reçu par le webhook signé (`kind: stop`, `from_number`), retire le SMS pour tous les usages, dans chaque organisation qui a écrit à ce numéro. Une confirmation part.

## Messages automatiques

- C'est une `Campaign` avec un `trigger` : mêmes accords, mêmes contrôles, même file. Elle ne finit pas ; un fait ajoute un destinataire (`Message.occasion`).
- L'accord demandé vient du déclencheur, jamais de l'auteur : questionnaire après un séjour, un repas ou un événement ; anniversaire ; offres pour « revenez ».
- Une seule version écrit à la fois. En activer une nouvelle arrête l'ancienne ; ce qu'elle n'avait pas envoyé est repris par la nouvelle. Le texte activé est figé.
- Seuls les faits postérieurs à la date de début comptent. Un message qui attend plus de sept jours est abandonné.
- **Pas d'approbation au seuil** : il n'y a pas d'audience à compter. Le droit `campaign_template.manage` suffit.
- Au plus un questionnaire par séjour et par 90 jours, et un vœu par an, dans tout le groupe.
- Les déclencheurs de la fidélité (niveau, points) viendront avec CRM-L8 et L9.

## Questionnaires

- Trois variantes, trois thèmes **écrits par l'hôtel**, figés à l'activation. Lien personnel : 30 jours, une réponse. QR code : sans envoi, donc sans accord préalable, et sans nom si le client le veut.
- L'accord « satisfaction » reste exigé avant l'envoi, jusqu'à l'avis d'un juriste local.
- Score : % de 9 et 10 moins % de 0 à 6 ; « échantillon faible » sous trente réponses. Le QR code n'entre pas dans le taux de réponse.
- **La page de remerciement propose la même publication d'avis à tous**, quelle que soit la note.
- Une note de 0 à 6 commentée prévient les responsables ; un humain ouvre la réclamation.

## Avis publics

- Saisis ou importés (CSV) ; aucune plateforme n'est lue, aucune réponse n'y est publiée. Un avis n'est rattaché à un client que si la personne qui saisit en est certaine ; un import ne rattache rien.
- Une réponse ou un avis ne se modifie ni ne se supprime (déclencheurs en base). Il se masque avec un motif ; sa note reste comptée. L'anonymisation efface le texte et garde la note.

## Droits

`guest_review.view` et `guest_review.manage` (Responsable relation client) ; `guest_review.view` (Directeur, Chargé de marketing) : rôles modèles, version 76.
