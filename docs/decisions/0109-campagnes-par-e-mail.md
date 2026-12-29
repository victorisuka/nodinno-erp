# 0109 — Relation client : modèles de messages et campagnes par e-mail (lot CRM-L6)

Spécifications CRM, sections 7 et 5.2. Une campagne écrit une fois à une audience ; tout envoi passe par `consents.can_contact`.

## Qui envoie

- Une campagne appartient à **un établissement** : l'accord d'un client vaut pour la société de cet établissement, pas pour le groupe. Les modèles, eux, sont communs à l'organisation.
- **Rien ne part tant que le domaine d'envoi n'est pas vérifié** : preuve de propriété, SPF, DKIM et DMARC sont lus dans le DNS. Il est relu chaque jour ; s'il n'est plus conforme, les responsables sont prévenus et l'envoi s'arrête.
- La lecture du DNS tient dans `core/services/dns.py` (enregistrements TXT seulement), sans bibliothèque ajoutée. Un DNS muet n'est pas un domaine faux : l'écran invite à réessayer.
- Les campagnes ont leur propre serveur d'envoi (`CAMPAIGN_EMAIL_*`), séparé des factures et des codes de connexion : une mauvaise réputation ne doit pas les toucher.

## Le message

- Des blocs (titre, texte, bouton, image) et quatre champs (`{prenom}`, `{etablissement}`, `{dernier_passage}`, `{code}`). Pas de HTML saisi. Un champ inconnu ou un lien sans `https://` est refusé à la publication et à l'envoi.
- Un champ qui peut être vide demande son texte de remplacement.
- L'adresse de l'hôtel et le lien de retrait s'ajoutent toujours. Le retrait en un clic des messageries (`List-Unsubscribe`, RFC 8058) est servi ; ses en-têtes ne sont pas repliés, sinon ils seraient codés et ignorés.
- Une offre porte ses conditions et sa date de fin, ou n'existe pas. Le logiciel n'applique pas la remise : la réception lit l'offre à partir du code.
- Une version publiée et le message d'une campagne lancée ne changent plus (déclencheurs en base).

## Partir

- Le décompte montre chaque étape : visés, joignables, avec accord, sous le plafond, retenus. Il est refait au lancement, et **chaque contrôle est refait pour chaque personne** juste avant son message.
- Au-dessus de `crm.campaign_approval_over` destinataires, une autre personne donne son accord. Ce circuit se mesure en destinataires, pas en argent (`ApprovalKind.counted`). Quiconque a modifié la campagne ne l'approuve pas. Un segment changé depuis l'accord ramène la campagne en brouillon.
- **Au plus une fois** : le message est marqué « envoi » avant l'appel au serveur. Une coupure au mauvais moment peut perdre un message ; elle n'en envoie jamais deux.
- Refus temporaire : trois essais, à 15 minutes puis 2 heures. Serveur en panne : essai toutes les 5 minutes, abandon après 24 heures.
- La base refuse un message parti sans l'accord qui l'autorise.

## Le bilan

- « Remis » veut dire accepté par le serveur et pas rejeté depuis. **Les ouvertures ne sont pas suivies.** Un lien suivi l'est par personne, sans le destinataire dans l'adresse.
- Le résultat se mesure par le code noté sur la réservation (`campaign_code`), rien d'autre. Le coût des envois viendra avec les SMS (CRM-L7).
- Un rejet définitif met l'adresse en quarantaine. Un signalement comme indésirable retire tous les accords par e-mail. À 0,1 % de signalements les responsables sont prévenus ; à 0,3 % la campagne se suspend.
- Les retours arrivent sur `crm/webhooks/messaging/generique`, signés (HMAC et heure). **L'adaptateur d'un prestataire réel reste à écrire quand il sera choisi** ; sans lui, rejets et signalements ne reviennent pas.

## Durée d'un accord

- `crm.consent_renewal_months` (36) se compte maintenant depuis **la dernière venue**, ou depuis l'accord s'il est plus récent.
- Le lien personnel d'un message vit 365 jours.

## Droits

`campaign.view`, `campaign.create`, `campaign_template.manage` (Chargé de marketing), `campaign.view` (Responsable relation client), `campaign.approve` (Directeur) : rôles modèles, version 75.
