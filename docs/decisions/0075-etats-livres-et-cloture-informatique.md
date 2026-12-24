# 0075 — États financiers, livres et clôture informatique (lot C-L6)

Spécifications Comptabilité, sections 5.2, 13 et 14.3 ; suite des décisions 0070 à 0074.

## Table de correspondance

- Un état n'est jamais saisi : il se calcule d'après les écritures validées et une **table versionnée** qui range les comptes dans
  les postes. Elle s'importe et se télécharge en CSV.
- Le numéro le plus long l'emporte. « 41D » ne prend le compte que débiteur, « 41C » que créditeur. Les comptes collectifs se
  lisent **tiers par tiers** : un fournisseur qui doit de l'argent ne cache pas ce qui est dû aux autres.
- Une personne prépare, une autre publie. Une table publiée ne change plus (déclencheur) ; un compte mouvementé sans poste empêche
  de la publier et de clôturer.
- **La table proposée par Nodinno n'est pas officielle.** Elle reprend les postes SYSCOHADA ; le comptable
  la contrôle avant de la publier.

## États (`/etats-financiers`)

- Bilan (brut, amortissements, net, exercice précédent) pour toute la société seulement. Compte de résultat en cascade, aussi par
  établissement. Du poste au compte, au grand livre, à l'écriture, à la pièce.
- Le résultat d'un exercice terminé mais pas encore affecté s'affiche au report à nouveau, sans écriture.
- Un état est **provisoire** tant qu'aucune clôture ne l'a arrêté. Ensuite, on relit les montants gardés par la clôture : une
  nouvelle table ne les change pas.

## Livres en PDF

- Livre-journal, grand livre, balance et états. Hors clôture, ils portent la mention « PROVISOIRE ».
- Le texte est dessiné directement, sans moteur de mise en page : 50 000 lignes, soit 1 250 pages, en une dizaine de secondes.

## Clôture informatique (dans `/exercices`)

- Mois fermés, dans l'ordre, dans un seul exercice. **Deux personnes** ont le droit `period.seal`, avec la double authentification.
  La seconde tape le nom de la période.
- La clôture refait la chaîne des empreintes, fige les mois, garde les cinq PDF et leurs empreintes. Son empreinte contient celle
  de la clôture précédente. L'attestation PDF la porte aussi : imprimée, elle garde la preuve hors de la base.
- La base refuse de rouvrir un mois clôturé, et de modifier une clôture ou un livre conservé.
- Le contrôle de nuit compare aussi les clôtures : recalculer toutes les empreintes d'écritures ne suffirait pas à tromper.
- Tout se fait dans la requête, sans tâche de fond : un livre incomplet ne peut pas exister.
- Clôturer décembre exclut la période d'inventaire. L'état annuel reste provisoire jusqu'à la clôture annuelle (C-L9).
- Date limite : fin du trimestre qui suit. Un seul rappel, trente jours avant, à ceux qui peuvent clôturer.

## Reporté ou à trancher

- Validation de la table par le comptable ; besoin éventuel d'un **agrément du logiciel**.
- Rythme de clôture réglable : non fait, la date limite est la même pour tous.
- Alerte de passage au système minimal : les seuils légaux ne sont pas connus, rien n'est affiché.
- Livre d'inventaire, flux de trésorerie, notes annexes et clôture annuelle : C-L9.
