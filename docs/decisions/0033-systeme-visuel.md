# 0033 — Système visuel et tableau de bord

## Choix

- **Une seule identité**, tirée du logo : bleu `#0d9ccf`, et la coupe à 45° réservée à la marque,
  aux icônes des cartes et au compte. Le logo est redessiné en vectoriel (`components/Logo.tsx`).
- **Contraste** : le bleu du logo ne porte jamais de texte blanc (3,1:1). Boutons et liens prennent
  `brand-700` (5,5:1). Un état est toujours écrit en toutes lettres ; la couleur l'appuie.
- **Jetons dans `index.css`** (`@theme`) : la rampe `neutral` de Tailwind est remplacée, si bien que
  les écrans existants suivent sans être réécrits. Un enfant direct de `Page` (`section`, `form`,
  liste, tableau) devient une carte.
- **Police du système** : rien à télécharger sur une connexion lente. Icônes dessinées dans le code.
- **Navigation** : barre latérale par module et rubrique, recherche d'écran (Ctrl K), tiroir sur
  téléphone. Le serveur décide toujours des écrans montrés ; `shell/nav.ts` ne fait que les habiller,
  et un écran qui n'y figure pas s'affiche quand même.
- **Boutons** : un envoi de formulaire est l'action principale (plein) ; les autres sont discrets,
  sauf `variant="primary"` ou `"danger"`.
- **Tableau de bord** : uniquement des données réelles, lues par les routes existantes. Une carte sans
  droit n'apparaît pas et n'appelle pas le serveur. Les courbes lisent les rapports figés des
  journées clôturées (RG-CLO-06) ; une seule mesure par graphique.
- **Couleurs des graphiques** vérifiées pour le daltonisme : inspectée `#0a7199`, propre `#3cb1da`,
  sale `#e0563f`. La légende porte toujours les nombres.
- **Format des dates** : le réglage `locale.date_format` n'était appliqué par aucun écran.
  `me/context` le renvoie (`date_format`) et les textes le suivent (`lib/dates.ts`).
- **Listes paginées** : le contenu reste affiché pendant la frappe dans un filtre ; le champ perdait
  le curseur à chaque lettre.

## Limites connues

| Sujet | Suite |
|---|---|
| Thème sombre | à planifier si besoin |
| Dates avec heure : format français fixe ou celui du navigateur | à reprendre avec les autres langues |
| Logo sur les documents PDF : ils portent l'identité de l'hôtel, pas celle de Nodinno | voulu |
