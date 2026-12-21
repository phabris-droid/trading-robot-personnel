# Piste 1, portage sur le financement : REJETÉE (21 décembre 2026)

Règles : `HYPOTHESE.md` (commit e78603e, avant calcul). Reproduire : `python -m recherche.portage.analyse` ;
`recherche.portage.final` n'a tourné qu'une fois (`FINAL_UTILISE.txt`).

## Données mises de côté, 1er janvier 2025 - 30 novembre 2026
| Placement (100 $) | Par an | Pire baisse |
|---|---|---|
| V1 : BTC et ETH, toujours placé | **+1,7 $ (+1,7 %)** | 0,3 % |
| V1, frais doublés | +1,4 $ | 0,4 % |
| Earn | +2 à +5 $ | risque de la plateforme |
| Acheter et garder BTC | -21,0 $ | 53 % |
| Panier des 20 plus échangées | -64,3 $ | 89 % |

2025 : +2,2 % ; 2026 : +1,0 %. BTC au-dessus de sa moyenne 200 j : +2,4 %/an ; en dessous : +0,9 %.
Condition manquée : plus de 5 % par an.

## Construction 2020-2024
| Variante | Par an | Pire baisse | Liquidations |
|---|---|---|---|
| V1 BTC+ETH toujours | +7,7 % | 0,9 % | 0 |
| V2 BTC+ETH si financement > 10 % | +6,0 % | 1,0 % | 0 |
| V3 les 5 plus forts financements | +4,7 % | 4,6 % | 12 |
| V4 comme V3, > 10 % | +5,0 % | 4,6 % | 9 |

V1 par année : 2020 +10,5 % ; 2021 +17,9 % ; 2022 +0,8 % ; 2023 +3,8 % ; 2024 +6,1 %. L'essentiel du gain
vient de 2020-2021. Aller chercher les plus forts financements sur des petites cryptos rapporte moins et
fait sauter la vente à découvert (liquidations).

## Contrôles
- Regard vers l'avenir : poids identiques avec l'historique coupé à 3 dates.
- Cryptos disparues : incluses (perpétuels délistés).
- Frais doublés : +7,3 % en construction, +1,4 % sur les données mises de côté.
- Essais multiples (120) : Sharpe dégonflé 1,00 en construction. Le gain était réel ; il a fondu.

## Écarts au protocole
- Frais du rééquilibrage hebdomadaire entre les deux comptes ajoutés après le premier calcul, avant
  d'ouvrir les données mises de côté (V1 : +8,1 % devient +7,7 %).
- Filtre de cohérence non écrit dans l'hypothèse : entrée refusée si perpétuel et comptant diffèrent de
  plus de 10 % (symbole réutilisé ou cotation fausse).

## Ce que le calcul ne voit pas
- La perte de la plateforme (FTX, 2022) : les deux jambes sont chez Binance.
- Les mouvements dans la journée au-delà du plus haut journalier, et la réduction forcée de positions.
- **Inexécutable avec 100 $** : contrat BTC minimum 50 $ pour 25 $ prévus (ETH : 20 $).
- Exigerait les contrats à terme, exclus par le cahier des charges V3 §1.
