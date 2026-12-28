# 0098 — Ressources humaines : congés, absences et compteurs (lot HR-L4)

Spécifications Ressources humaines, sections 6, 11.1 et 14.4. Suite des décisions 0095 à 0097.

## Types d'absence

- L'ERP fournit huit types : congé annuel, repos à récupérer, maladie ou accident, maternité, événement familial, sans solde,
  formation, absence non justifiée. L'organisation ajoute les siens, avec un nombre de jours par événement.
- **Comment chacun est payé reste « à préciser »** tant que l'organisation ne l'a pas dit : l'ERP ne le suppose pas.
- Les événements familiaux relevés pour la RDC sont proposés avec leur source secondaire ; rien n'est créé sans un clic.
- Les jours fériés sont saisis par l'organisation. **Aucun n'est fourni.**

## Compteurs

- Un solde est la **somme de lignes immuables** (`leavemovement_frozen`) : reprise, acquisition, pris, rendu, ajustement. Il ne se saisit
  jamais. Seules la reprise (une fois, en première ligne) et la correction s'écrivent à la main, avec un motif.
- Une demande réserve ses jours dès son envoi. Le premier jour de l'absence, la ligne « pris » remplace la réservation.
- **Rien ne s'acquiert sans règle validée par le responsable RH.** L'écran le dit. Pour les jours par an, l'ERP ne propose aucune valeur :
  les sources trouvées se contredisent (12 ou 18 jours ouvrables).
- L'acquisition se fait par mois entier de contrat, sans suspension, une fois par contrat et par mois (`hr_leave_accrual_once`). Le mois
  manqué se rattrape seul. La reprise contient déjà tout ce qui la précède.
- Le décompte des jours (ouvrables, ouvrés ou calendaires) est aussi une règle du profil social ; sans elle, une demande de congé
  compté est refusée. Dimanches et fériés sont alors exclus.
- `hr.leave_advance_days` (0) autorise un solde négatif, par organisation ou établissement.

## Demander et répondre

- Le salarié demande depuis « Mon espace », avec un aperçu des jours et du solde. Le chef saisit pour une personne sans compte.
- Le chef du service répond : accepter, refuser avec un motif, ou proposer d'autres dates. Si la personne prend ces dates, le chef
  confirme ensuite. **Personne ne répond à sa propre demande.**
- Au-delà de `hr.leave_second_days` (5) jours, **une autre personne, qui voit tout l'établissement, donne un second accord**. Maladie,
  maternité, événement familial et absence constatée n'en demandent pas.
- Avant de répondre, le chef voit les autres absents, les créneaux à pourvoir et les besoins qui ne seront plus couverts.
- Une période fermée interdit ou limite les congés d'un service ou de l'établissement, jamais une maladie ni un événement familial.
- Deux absences accordées à une personne ne se chevauchent pas, garanti par la base (`hr_leave_request_once`). Une absence ne sort pas du contrat
  signé. Tout est revérifié à l'accord.
- Annuler une absence accordée, ou enregistrer un retour anticipé, demande le même niveau d'accord. Les jours reviennent par une ligne
  inverse ; les créneaux libérés ne sont pas rendus à la personne.
- Une maladie interrompt un congé en cours seulement si la règle validée le prévoit : la suite du congé reprend après.

## Planning

- L'accord **libère les créneaux** : l'ERP publie une nouvelle version du planning où ils sont « à pourvoir ». Un brouillon en cours est
  gardé et corrigé de même. Une personne absente ne peut plus être planifiée.

## Confidentialité

- Pour une maladie, une maternité ou un événement familial, **le chef lit seulement « Absent »**. Le type demande
  `employee.view_private` (service RH).
- Ni notification, ni journal, ni événement publié ne porte le type. Le certificat est « reçu le », sans fichier ni diagnostic (R6).

## Écart avec les spécifications

- Les demandes **ne paraissent pas dans la boîte commune** `/approbations` (EF-TRA-50 et 52). Le composant commun raisonne par rôle et
  par montant ; il ne sait pas désigner « le chef de ce service ». Elles se traitent sur `/absences`, avec une notification. La
  délégation d'approbation ne s'y applique donc pas : le responsable RH répond à la place d'un chef absent.
- Un seul seuil en jours remplace un plafond par rôle.

## Correction des lots HR-L2 et HR-L3

- Les déclencheurs qui figent une ligne refusaient toute mise à jour **par une autre personne que la dernière**, car ils comparaient
  aussi `updated_by_id`. Un second utilisateur ne pouvait donc ni publier la version suivante d'un planning, ni suspendre un contrat
  signé, ni y joindre un fichier, ni retirer une règle. La migration `0009_modifie_par` corrige les cinq fonctions ; le reste demeure
  figé. Les essais n'avaient employé qu'un utilisateur : deux tests couvrent maintenant le cas.

## Droits

- `leave_request.approve` : responsable RH, directeur, et chef de service dans ses services. `leave_balance.adjust` : responsable RH.
  `TEMPLATE_VERSION` 65.

## À trancher

- Jours de congé annuel par an en RDC, ancienneté, durée de service exigée, décompte, effet d'une maladie : conseil juridique local.
- Report ou perte des jours en fin d'année : non géré, à fixer selon la loi. Rien ne se perd aujourd'hui.

## Limites

- Un journalier ou un stagiaire n'acquiert rien seul ; une correction motivée reste possible.
- Le solde payé au départ et le blocage d'une période de paie close viennent avec HR-L7. La prévision d'occupation face aux absences
  vient avec HR-L9.
- Les absences se comptent en jours entiers.
