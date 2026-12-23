# Rapport final : ce robot gagne-t-il de l'argent ?

Écrit pour le propriétaire du robot. Date : 21 décembre 2026. Branche `revue-quant-2026-12`.
Chiffres rejouables : `python -m research.experiments.rapport_final` (et les scripts cités).

## Verdict

**Non démontré, et probablement non démontrable avec les données disponibles.**
Aucune des stratégies du robot, telle qu'elle tourne aujourd'hui (bougies 1 h), ne gagne après frais sur
5 ans. Une seule piste reste debout (la cassure en 1 jour), mais son gain est trop petit et trop
incertain pour qu'on puisse dire qu'il existe. Je ne recommande pas de risquer de l'argent réel
en comptant sur elle.

## 1. Ce qui est établi (mesures, pas opinions)

| Test (5 ans, frais réels) | Résultat |
|---|---|
| 3 stratégies × 6 marchés, bougies 1 h | les 6 combinaisons perdent après frais (frais = 15 à 23 % du risque) |
| Robot entier, 4 ans, suspension par marché | 1 h : −6,9 $ ; 4 h : −9,4 $ ; 1 jour : +12,1 $ |
| Robot + modèle, 5 critères | 0 critère sur 5, dans les deux versions testées |
| Apprentissage (`ml3`, 7 méthodes) | +5,5 $ sur 4 ans, −4,8 $ avec frais doublés, 2 années sans trade |
| Fibonacci | −19 $ (1 jour), −45 $ (4 h), −70 $ (1 h) |

Le robot en ligne n'a, de son côté, **jamais passé un seul trade** : 0 position, 0 ordre, 458 décisions
bloquées par la règle du plancher (qui compte l'argent placé en Earn comme une perte de 100 %).

## 2. La seule piste restante : la cassure en 1 jour

Trouvée sur BTC, ETH, SOL, puis confirmée sur 13 autres cryptos qui n'avaient pas servi à la trouver.

| Mesure | Valeur |
|---|---|
| Trades | 396 sur 4 ans |
| Gain moyen après frais | +0,090 R par trade |
| Intervalle de confiance à 95 %, trades indépendants | **−0,041 à +0,222 R** |
| Intervalle de confiance à 95 %, mois tirés en bloc (plus honnête) | **−0,208 à +0,361 R** |
| Statistique t | 1,35 (il en faudrait environ 1,65) |
| Chance que ce soit du hasard | 0,31 (le critère était < 0,05) |
| Frais doublés | +0,061 R |
| Sans les 10 meilleurs trades | +0,041 R (ces 10 trades portent 56 % du gain) |
| Par année | +0,100 ; +0,169 ; +0,162 ; **−0,140** |

**Lecture :** les deux intervalles contiennent zéro. Les données sont compatibles avec « légèrement
gagnante », avec « nulle » et avec « perdante ». Le chiffre +0,090 R est une estimation, pas un fait.
Quatre critères sur cinq sont passés, mais pas celui qui compte le plus (le hasard).

## 3. Essais multiples

Le registre compte **81 variantes nouvelles** testées sur 12 essais (et non « une centaine » comme je
l'avais dit). Plus on teste de variantes, plus l'une d'elles paraît bonne par pur hasard.

- Pour garder 5 % de risque global sur 81 essais, il faudrait un p inférieur à **0,0006**. La piste est à 0,31.
- Corrigé (Šidák, 81 essais), son p vaut **1,00** : elle ne se distingue pas de ce qu'on obtient en
  essayant des choses au hasard.
- En ne comptant que les 3 essais propres à cette piste, le p corrigé reste à **0,67**.

La piste a été confirmée hors échantillon, ce qui l'aide, mais la confirmation elle-même ne passe pas le critère
du hasard. Elle reste donc une **hypothèse**, pas un résultat.

## 4. Puissance : pourquoi on ne pourra pas conclure

Écart-type d'un trade : 1,34 R. Pour distinguer +0,09 R de zéro avec 80 % de chances :

- **1 361 trades** : environ 14 ans sur 13 cryptos, **environ 59 ans sur BTC, ETH et SOL seuls** ;
- pour +0,05 R : 4 408 trades (44 ans sur 13 cryptos).

Après 6 mois sur 3 cryptos (environ 15 trades), l'erreur type est de 0,34 R, soit près de quatre fois
l'effet cherché. **Un essai à blanc de quelques mois ne peut conclure ni dans un sens ni dans l'autre.**
Si le robot gagnait pendant cet essai, ce serait de la chance autant que de la compétence ; s'il perdait,
cela ne prouverait rien non plus.

## 5. Limites de ces mesures (elles penchent plutôt en faveur du robot)

- **Biais du survivant** : les 13 cryptos existent encore aujourd'hui, celles qui ont disparu manquent.
- **Marché haussier** sur une bonne partie de la période, favorable à un robot qui n'achète que.
- **Coûts** non vérifiés sur compte réel (niveau de frais, spreads, stops non exécutés) : `COUTS.md`.
- **Jamais exécuté en réel** : aucune mesure de glissement ou de refus d'ordre réels.
- Les actualités et l'IA ne sont pas rejouées (elles ne peuvent que bloquer des entrées).

Aucune de ces limites ne joue en défaveur du robot de façon connue : si elles pèsent, c'est vers le bas.

## 6. Règle d'arrêt, fixée maintenant avant de voir de nouvelles données

1. **Ne jamais compter l'essai à blanc comme une preuve.** Il sert à vérifier que le robot fonctionne
   (ordres, stops, journaux), pas qu'il est rentable.
2. **Abandonner la cassure en 1 jour** comme source de gain si, sur les trades réellement observés
   hors échantillon (essai à blanc ou réel), le gain moyen est ≤ 0 après **100 trades**.
3. **Déclarer « non démontré »** si, après **400 trades** observés hors échantillon, la statistique t reste
   sous 2,0. Aucune nouvelle variante ne se teste avant ce seuil.
4. **Toute nouvelle variante** s'inscrit au registre avant d'être lancée, et son seuil de p est corrigé
   du nombre total d'essais.
5. **Argent réel :** uniquement comme expérience dont on accepte de perdre la totalité (100 $ par
   plateforme selon le cahier des charges), jamais sur la foi de ce rapport.

## 7. Ce que je conseille

- Ne pas réactiver le mode réel tant que la règle du plancher n'est pas corrigée **et** que la
  protection de rentabilité n'est pas remise (étapes 2 et 3, à décider ensemble). Corriger l'une
  sans l'autre ferait trader de l'argent réel avec des stratégies mesurées perdantes.
- Garder l'essai à blanc pour tester la mécanique, avec la règle d'arrêt ci-dessus.
- Accepter que le robot, sous sa forme actuelle, soit un **outil d'automatisation à risque borné** et non une
  source de revenu démontrée.
