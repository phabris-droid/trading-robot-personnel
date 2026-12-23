# Hypothèses de coûts de la recherche

Les valeurs viennent de `config/config.yaml` (section `costs`) : la recherche utilise **exactement**
celles du robot, pas des valeurs plus favorables. Elles sont lues par `research.couts`.

| | Frais par côté | Spread (total) | Financement par jour | Glissement d'un stop |
|---|---|---|---|---|
| Binance spot | 0,10 % | 0,01 % | 0 | 0,05 % |
| Capital.com CFD | 0 | 0,01 % | 0,02 % | 0,02 % |

## Comment un trade est rejoué
- **Entrée** : à l'ouverture de la bougie suivant le signal, avec une demi-spread défavorable.
- **Stop** : touché si le plus bas (achat) passe sous le stop ; exécuté au stop, ou à l'ouverture
  s'il y a un trou, puis diminué du glissement. **Objectif** : exécuté à son prix, sans glissement.
  **Sortie de la stratégie** : à l'ouverture de la bougie suivante.
- **Frais** : pourcentage du prix, à l'entrée et à la sortie. **Financement** : compté pour chaque
  heure de détention, week-ends compris, dans les deux sens (choix prudent).
- **Coût en R** : `research.couts.cout_en_r` (R = distance entrée-stop). Tests : `tests/test_couts.py`.
- **Frais doublés** (`doubler`) : le même coût est retiré une seconde fois. Un résultat qui ne survit
  pas à ce test dépend d'hypothèses de coûts trop favorables.

## Ce que ça coûte en pratique (mesuré le 19 déc. 2026, 4 ans)
Part du risque d'un trade absorbée par les coûts :

| Bougies | Binance | Capital.com |
|---|---|---|
| 1 h | 16 à 23 % | 15 à 17 % |
| 4 h | 8 à 11 % | 14 à 15 % |
| 1 jour | 3 à 4 % | 16 à 28 % |

La part du gain avant frais qui reste après les frais est ce qui décide de tout : en 1 h, aucun couple
stratégie-plateforme ne gagne assez avant frais pour les payer.

## Ce qui n'est PAS modélisé
- Stop-limit Binance non exécuté (la limite est à 0,5 % sous le stop) ; ordres refusés ; exécutions
  partielles ; latence de l'API.
- Élargissement du spread pendant une annonce ou un week-end ; trous de cotation du forex.
- Actualités, calendrier et IA (ils ne peuvent que bloquer : ils réduiraient les trades, pas les
  gains par trade, sans preuve qu'ils améliorent).
- Taille minimale d'ordre Binance (5 $) : elle est appliquée par `position_size`, pas vérifiée à part.

## Hypothèses non vérifiées (à confirmer avant tout argent réel)
1. **Niveau de frais Binance** : 0,10 % suppose le niveau de base sans remise BNB. Le niveau réel du
   compte n'a pas été lu.
2. **Spread réel** de 0,01 % : valable pour BTC et ETH en temps normal, probablement optimiste pour SOL
   et pour le forex pendant une annonce.
3. **Financement Capital.com** de 0,02 %/jour (environ 7 %/an) : taux unique pour EURUSD, GBPUSD et
   l'or, alors que le vrai taux dépend de l'instrument et du sens.
4. **Prix Capital.com** : l'historique vient de la plateforme de démonstration, qui peut différer du
   compte réel.
5. **Glissement des stops** (0,05 % et 0,02 %) : valeurs prudentes jamais comparées à des exécutions réelles
   (le robot n'a jamais exécuté de trade).

## Simplifications de la simulation du robot entier (`research.simulation`)
- Capital mesuré sur les **gains réalisés** (pas de valeur latente des positions ouvertes).
- La pause « baisse de 10 % » dure 24 h ; le plancher arrête l'année.
- Une position par marché ; une suspension de stratégie est jugée **marché par marché**, comme le
  moteur depuis la branche `revue-quant-2026-12`.
- Les chiffres publiés avant le 20 déc. 2026 utilisaient une suspension par stratégie : ils sont
  légèrement différents (par exemple 1 h : -4,1 $ avant, -6,9 $ après).
