---
description: Revue avant mise en ligne par les deux agents spécialistes (trading + cybersécurité), en parallèle
---

Fais relire le changement en cours (`git diff` contre `origin/prod`, ou la cible donnée : $ARGUMENTS)
par les deux agents spécialistes, **en parallèle** :

1. `trading-specialiste` : règles absolues, coûts, risque, disjoncteurs, preuve de rentabilité.
2. `cybersecurite` : secrets, clés, accès, conteneur, CI/CD, interfaces, IA.

Donne-leur la liste des fichiers modifiés et rappelle-leur : lecture seule, jamais `.env`, jamais le VPS.

Puis, **toi seul** (jamais eux) :
- fusionne les deux avis en un tableau court : constat, gravité, qui décide ;
- si un avis est BLOQUANT ou CRITIQUE : propose la correction, n'envoie rien en ligne ;
- termine par « effet attendu sur le gain » (aucun / négatif / non démontré) et la liste des actions
  qui restent au propriétaire.

Aucun commit, aucun push, aucune mise en ligne sans l'accord explicite du propriétaire.
