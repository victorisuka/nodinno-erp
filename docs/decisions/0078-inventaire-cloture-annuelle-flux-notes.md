# 0078 — Inventaire, clôture annuelle, flux et notes annexes (lot C-L9)

Spécifications Comptabilité, sections 12.2 à 12.5, 13.1, 14.6 et 15.5 ; suite des décisions 0070 à 0077.

## À-nouveaux : figés, mais sans écriture

- Les comptes de bilan se **cumulent** d'un exercice à l'autre : balance, lettrage et balance âgée lisent toutes les écritures. Une
  écriture d'à-nouveaux compterait donc chaque solde deux fois. **La spécification (12.3) en prévoyait une ; ce choix s'en écarte et
  est à confirmer par le comptable.**
- Tant que l'exercice est ouvert, les à-nouveaux se calculent. À la clôture, ils sont figés dans `accounting_openingline` : un solde
  par compte, établissement et devise ; une ligne par pièce encore ouverte pour un compte de tiers.
- Avant de figer, l'ouverture est comparée à la balance de clôture, compte par compte et tiers par tiers (RG-CLA-01).

## Clôture annuelle (`/cloture-annuelle`)

- Cinq étapes dans l'ordre : fermer les mois, répondre aux travaux d'inventaire, lever les contrôles, accepter les états, clôturer.
  Un point bloquant se lève ; un avertissement se justifie par écrit.
- L'acceptation des états vaut pour les écritures présentes : une écriture de plus, et elle est à refaire.
- **Deux personnes** : l'une demande, l'autre prononce, avec double authentification. Droit `fiscal_year.close`.
- Tout se fait dans une transaction : charges et produits soldés vers un compte 13 par une vraie écriture (origine `cloture`), par
  établissement ; livres conservés ; à-nouveaux figés ; exercice fermé. Rien ne se rouvre, la base le refuse aussi.
- Cette clôture prolonge la chaîne d'empreintes des clôtures mensuelles. Un mois de l'exercice suivant ne se clôture qu'après elle.
- L'écriture qui solde les comptes n'entre ni dans le compte de résultat, ni dans le résultat de l'hôtel, ni dans la balance avant
  clôture. Le journal et le grand livre la montrent.
- Échéance affichée : quatre mois après la fin de l'exercice (RG-CLA-04).

## Travaux d'inventaire

- Onze travaux. Chacun attend une réponse : fait, ou sans objet avec un motif.
- Nodinno propose les comptes et fait le calcul (part d'un montant, jours après la clôture) ; le calcul s'écrit dans le libellé.
  L'écriture reste en brouillard : elle suit le circuit de toute saisie.
- **Écarts de conversion** : calculés au taux de clôture du Socle ; sans taux, refus. Tiers : écart latent (478, 479), extourné à
  l'ouverture. Banques et caisses : résultat (676, 776). Avances reçues ou versées (409, 419) : non réévaluées. La provision pour
  perte latente se saisit à la main, dans « Congés à payer et provisions ».
- Une écriture d'inventaire se corrige à sa date tant que l'exercice est ouvert. Son extourne va au premier mois ouvert.

## Affectation du résultat

- Une écriture en brouillard dans l'exercice suivant, une seule par exercice. Le total doit égaler le résultat. Chaque ligne se
  partage entre établissements selon leur résultat ; l'arrondi va au dernier.

## Flux de trésorerie et notes annexes (`/etats-financiers`)

- Les flux se calculent depuis les écritures : chaque compte hors classe 5 rejoint une ligne. Le total retombe toujours sur la
  variation de trésorerie. Aucun montant ne s'ajuste. La balance reprise de l'ancien système compte comme trésorerie d'ouverture.
- Vingt-cinq notes, **numérotées par Nodinno** : tableaux calculés et textes rédigés. Seuls les textes se saisissent (RG-ETA-05).
- Flux, notes, livre d'inventaire et à-nouveaux s'éditent en PDF, provisoires puis conservés à la clôture.

## Reporté ou à trancher avec le comptable

- À-nouveaux sans écriture ; comptes proposés pour chaque travail ; classement des comptes dans les flux ; liste et ordre des notes ;
  avances non réévaluées.
- Calcul des amortissements et tableau des immobilisations : C-L10. D'ici là, la dotation se saisit.
- Erreur significative sur un exercice clôturé : écriture manuelle au report à nouveau, avec la note « Corrections d'erreurs ».
- Dépôt des états auprès d'une administration : aucun format supposé.
