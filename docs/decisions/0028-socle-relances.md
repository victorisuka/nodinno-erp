# 0028 — Socle : relances des factures échues (EF-SOC-14 ; PMS, 9.2)

## Choix

- **Préparées, jamais automatiques.** Le Socle exclut les relances automatiques ; le PMS demande
  des échéances paramétrables. Le logiciel calcule donc qui relancer et quand, prépare la
  lettre et prévient l'équipe ; une personne relit et envoie.
- **Dans le Socle**, pour tous les modules et tous les clients, sociétés d'abord. Le client de
  passage n'est jamais relancé.
- **Échéances** : `socle.reminder_first_days` (3 jours après l'échéance) et
  `socle.reminder_interval_days` (15 jours entre deux), réglables par établissement.
- **Trois niveaux** (rappel, relance, dernière relance), puis un responsable décide. Une lettre
  reprend toutes les factures échues du client, au niveau le plus avancé.
- **Aucun montant ajouté** : ni intérêts, ni frais, ni mention légale. Les textes proposés se
  modifient avant l'envoi. RG-AGE-04 : la facture reste émise.
- **Suspension par facture**, avec motif (contestation, accord en cours).
- **Encaissement non affecté** signalé avant de relancer. Une lettre encore en attente
  est abandonnée si une de ses factures est réglée, même en partie, ou suspendue entre-temps.
- **Relance faite autrement** (téléphone, courrier) : notée, elle compte dans les niveaux.
- **Envoi** : `core/services/outgoing.py` porte désormais le suivi et les reprises, partagés avec
  les confirmations (0027). Les dix premières factures de la lettre sont jointes si leur PDF
  existe et si leur certification le permet (RG-FAC-13).
- **Permission** `reminder.send`, donnée aux rôles modèles directeur et comptable (version 18).
- `pms/services/alerts.py` a rejoint `core/services/notifications.py`.

## Limites connues

| Sujet | Suite |
|---|---|
| Lettre en français seulement | comme les factures |
| Une lettre par établissement, pas par groupe d'hôtels | à planifier si demandé |
| Pas d'intérêts de retard ni de recouvrement | hors périmètre du Socle |
