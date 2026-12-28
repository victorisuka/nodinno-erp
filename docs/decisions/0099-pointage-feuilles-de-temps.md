# 0099 — Ressources humaines : pointage et feuilles de temps (lot HR-L5)

Spécifications Ressources humaines, sections 5, 11.3, 14.1 et 15. Suite des décisions 0095 à 0098.

## Tablette (`/pointage`)

- **Aucune session.** Le responsable RH déclare la tablette et obtient un code de 8 caractères, valable 15 minutes et une fois. Il
  s'échange contre une clé d'appareil ; le serveur n'en garde que l'empreinte. Elle donne l'organisation et n'ouvre que les routes
  `hr/clock…`, limitées à 180 appels par minute et par tablette.
- La personne saisit son matricule puis son code. Les seuls chiffres du matricule suffisent s'ils ne désignent qu'une personne.
- L'écran ne montre que le nom, la situation et l'heure, puis revient à l'accueil. La photo est un réglage (`hr.clock_photo`, non).
- Révoquer est définitif. S'il reste des pointages à envoyer sur l'appareil, un motif est exigé.

## Code personnel

- 4 à 8 chiffres, ni suite ni répétition, haché avec un secret du serveur. Cinq erreurs le bloquent 5 minutes sur cette tablette. Le
  refus ne dit jamais si le matricule existe.
- **Le service RH ne connaît aucun code en usage** : il remet un code provisoire (7 jours, montré une fois), que la personne remplace à
  son premier pointage. Avec un compte, elle le change dans « Mon espace » en redonnant son mot de passe.

## Pointages

- Une seule table immuable, `hr_timeentry` (`hr_timeentry_frozen`). **Une correction est une nouvelle ligne** qui remplace ou écarte
  l'ancienne, avec un auteur et un motif. Pas de table de corrections séparée.
- L'appareil numérote chaque geste : un renvoi, ou le même geste à moins d'une minute, ne compte qu'une fois.
- Pointer dans un établissement où l'on n'est ni affecté ni prévu est accepté, et signalé aux deux chefs.
- Une présence est coupée au bout de 16 heures : au-delà, le départ est tenu pour oublié.

## Sans réseau

- La tablette chiffre chaque pointage avec une clé publique (RSA-OAEP) reçue à l'association ; **elle ne peut pas le relire**, et aucun
  code n'y est lisible. La clé privée, chiffrée, reste au serveur.
- Le nom n'est pas affiché : le code ne se vérifie qu'au retour du réseau. Un pointage refusé n'est pas inventé : le chef est prévenu.
- L'heure retenue est celle de l'appareil, corrigée de son écart avec le serveur à l'envoi. Au-delà de 5 minutes, l'écart est signalé.
- Cela demande une page servie en HTTPS (ou `localhost`), comme tout chiffrement dans un navigateur.

## Feuille de temps

- Une journée par personne, par jour de travail **et par service** : chaque chef valide ce qui le concerne. Le contrat retenu est écrit
  à la validation. Une nuit compte le jour où elle commence. Une présence d'une traite sur deux services compte dans chacun.
- Les heures comptent **dans le créneau**. Avant ou après, elles sont montrées et ne comptent qu'après une réponse du chef. En dessous de
  `hr.late_tolerance_minutes` (5), un écart n'est ni signalé ni soumis à réponse.
- La pause pointée remplace la pause prévue ; le chef peut la corriger avec un motif.
- **Aucune retenue automatique pour un retard.** Un départ manquant bloque la validation : aucune heure n'est inventée.
- « Présent comme prévu » écrit les pointages du créneau avec un motif, pour un service sans tablette.
- Une journée validée garde ses chiffres, même si le planning ou un réglage change. Un pointage arrivé après coup la rouvre.
- L'écran envoie les minutes qu'il montrait : si elles ont changé, la validation est refusée.

## Qui valide

- `time_entry.create_manual` et `timesheet.validate` : responsable RH, et chef dans ses services ; `timesheet.validate` seul pour le
  directeur. `TEMPLATE_VERSION` 66. **Personne ne corrige ni ne valide ses propres heures.**
- Le salarié est prévenu d'une correction et peut contester une journée validée. Le chef corrige ou maintient avec une réponse. Au
  second désaccord, seule une personne qui voit tout l'établissement tranche ; sa réponse est finale.

## Rappels

- Toutes les 5 minutes (`watch_attendance`), là où une tablette est en service : pas d'arrivée 15 minutes après le début (chef) ; pas
  de départ 2 heures après la fin (chef et salarié) ; le lundi à 8 h, feuilles de la semaine passée. Chacun une seule fois.

## Reporté

- Pointage depuis le téléphone (R9). Verrouillage des feuilles à la clôture de la période : lot HR-L7. Classement en heures
  supplémentaires, de nuit ou de jour férié : décision 0100.
