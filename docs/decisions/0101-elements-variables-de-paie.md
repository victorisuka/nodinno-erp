# 0101 — Ressources humaines : éléments variables de paie (lot HR-L7)

Spécifications Ressources humaines, sections 7, 11, 13 et 15. Suite des décisions 0098 (absences), 0099 (feuilles) et 0100 (heures). Choix R10 : export générique.

## Période

- Une période appartient à une **société**, pas à un établissement. Il faut le droit de clôture dans chacun de ses établissements pour l'ouvrir ou la lire.
- La première commence au jour choisi ; chaque suivante commence le lendemain de la précédente. Une seule est en cours. La base refuse un chevauchement.
- Ouverte → en contrôle (après son dernier jour ; la saisie des chefs se ferme) → clôturée → exportée. En contrôle → ouverte reste possible.
- Une période en contrôle empêche de désactiver le module.

## Contenu

- **L'ERP ne calcule aucun salaire** : il transmet des minutes, des jours, des montants saisis et des faits (entrée, départ, avenant, suspension).
- Tant qu'elle est en cours, son contenu se calcule à chaque lecture. La clôture l'écrit ligne par ligne, avec son origine ; la base refuse ensuite tout changement.
- Le contenu est **ce qui est dû moins ce qui est déjà parti**. Un écart sur une période clôturée devient donc de lui-même une ligne de régularisation, qui porte la période
  corrigée. Aucun ancien fichier n'est repris.
- Pour les anciennes semaines, seules celles où quelque chose a changé depuis la dernière clôture sont relues, avec une heure de marge ; toutes le sont si une règle
  sociale ou un jour férié a changé.
- Les heures supplémentaires d'une semaine coupée partent dans la période où elle finit. Une nuit compte au jour où elle commence.
- Une journée transmise puis rouverte garde ses lignes jusqu'à sa nouvelle validation : la paie ne reçoit pas une annulation suivie d'une reprise.
- Une absence à cheval se partage selon le profil social ; la somme des parts est exactement son décompte.
- Au départ, le solde de congé et de repos à récupérer passe en paie et le compteur revient à zéro. **Un solde négatif est signalé, jamais retenu.**

## Primes et retenues

- L'organisation crée ses rubriques ; aucune n'est proposée. La nature (prime, indemnité, acompte, avance, retenue) ne change plus.
- L'auteur n'accorde pas ; personne ne saisit ni n'accorde pour soi. Le Responsable RH saisit, le Directeur accorde.
- Une retenue demande une pièce. L'écran rappelle que sa légalité dépend du pays ; l'ERP ne la juge pas.
- Un montant accordé ne se modifie pas : on l'arrête ou on l'annule. Déjà parti, il revient par une ligne inverse.
- Le montant n'entre ni dans le journal ni dans une notification.

## Clôture et verrous

- La clôture attend les feuilles, les pointages incomplets, les contestations, les absences et les montants sans réponse. Le responsable RH passe outre **par personne**, avec un
  motif, jamais pour lui-même. Ce qui est validé ensuite est régularisé.
- Des heures sans règle sociale validée bloquent la clôture, sans exception possible.
- En contrôle et après la clôture, seul le détenteur de `payroll_period.close` change une feuille ou une absence de ces dates. Un second accord d'absence reste possible.
- Le salarié conteste une journée jusqu'à la clôture ; ensuite il s'adresse au service RH.
- Un avenant qui prend effet dans une période clôturée est refusé ; la différence se saisit comme élément de paie.

## Export

- CSV ou Excel ; une ligne par élément, ou une colonne par élément. Table de correspondance par société ; sans code, le nom de l'élément reste et l'écran le signale.
- Chaque export a un motif, un numéro et une empreinte. Salaire de base et compte de paiement : sur demande, chacun avec son propre droit, consultation journalisée.
- Le fichier chiffré est effacé après `hr.payroll_file_days` (30 jours par défaut, à confirmer) ; la trace reste et l'export se refait à l'identique.

## Reporté

- **Premier jour de la semaine de paie réglable** : annoncé pour ce lot, non fait. Planning, feuilles et classement partagent la semaine du lundi au dimanche, valeur proposée
  par les spécifications. À reprendre si un client en a besoin.
- Format propre à un logiciel de paie : quand le client pilote l'aura choisi. Pourboires : HR-L9.
- Mesure : 500 salariés et 15 000 lignes clôturés en 12 secondes ; pas de tâche de fond nécessaire (objectif : 2 minutes).
