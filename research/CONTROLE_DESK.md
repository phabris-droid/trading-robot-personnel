# Contrôle « desk quant » de la cassure en 1 jour (21 décembre 2026)

Reproduire : `python -m research.experiments.univers` puis `python -m research.experiments.controle_desk`.
Le moteur rapide redonne la confirmation (396 trades, +0,090 R) et les mêmes trades que
`research.simulation.signaux`.

## 1. Survivant
| Univers, 4 ans | Trades | Moyenne | t |
|---|---|---|---|
| 13 cryptos de la confirmation (toutes cotées avant la fenêtre, mais choisies aujourd'hui) | 396 | +0,090 R | 1,35 |
| Toutes les paires USDT, délistées comprises | 7 780 | -0,001 R | -0,07 |
| dont délistées | 1 895 | -0,035 R | -1,17 |
| 16 plus échangées de l'année précédente (délistées comprises) | 482 | +0,181 R | 2,98 |
| 50 plus échangées de l'année précédente | 1 348 | +0,049 R | 1,38 |

Sur 2019-2026, de 8 à 100 plus échangées : de +0,15 à +0,08 R, toujours positif.

## 2. Regard vers l'avenir
Aucun trouvé : historique coupé à 4 dates sur BTC, ETH, XRP, ADA, résultats identiques.

## 3. Essais multiples (106 variantes au registre)
Sharpe dégonflé : 0,13 sur les 13 cryptos ; 0,85 sur les 16 plus échangées. Seuil habituel : 0,95.
Le calcul suppose des trades indépendants : il est optimiste.

## 4. Robustesse (16 plus échangées, 962 trades, +0,152 R)
| Année | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|
| BTC | +94 % | +302 % | +60 % | -64 % | +156 % | +121 % | -6 % | -48 % |
| R moyen | +0,03 | +0,32 | +0,12 | -0,28 | +0,26 | +0,17 | +0,12 | +0,14 |

- Réglages (15 variantes) : toutes positives, sur les 13 (+0,01 à +0,13) comme sur les 16 (+0,10 à
  +0,23). Plateau, pas un pic. Aucune variante n'est retenue.
- 5 meilleurs trades : 7 % du gain (16 cryptos), 28 % (13), 47 % (BTC, ETH, SOL).
- Frais doublés : +0,128 R (16), +0,061 R (13).

## 5. Taille d'échantillon
Écart-type 1,3 R. Pour distinguer +0,09 R de zéro : environ 1 360 trades (+0,15 R : environ 480).
BTC, ETH, SOL : 27 trades par an, soit environ 50 ans. 16 cryptos : environ 120 signaux par an.

## 6. Dollars (100 $, 1 $ risqué)
| | Par an | Baisse maximale |
|---|---|---|
| Règle, 16 plus échangées, 2 places (2019-2026) | +6,6 $ | 12,8 $ |
| Règle au taux des 13 cryptos (27 trades/an) | +2,5 $ | |
| Acheter et garder BTC (4 ans) | +28 $ | 65 % |
| USDT Earn (taux variable, non confirmé pour décembre) | environ 2 à 5 $ | risque de la plateforme |

Position médiane : 8,4 $ ; 93 % des signaux sous 15 $. Le robot accepte ces tailles (son seuil de 15 $
porte sur le capital) ; le minimum de Binance est d'environ 5 $.

## Ce qui reste fragile
Le choix « les plus échangées de l'année précédente » a été fait après les autres résultats. Il est
raisonnable, mais seul le suivi en avant peut le confirmer.
