# Résultat : suivi de tendance diversifié (21 décembre 2026)

**Hypothèse REJETÉE.** Règles et critères : `HYPOTHESE.md` (commit c235e1c, avant tout calcul).
Reproduire : `python -m recherche.donnees`, puis `python -m recherche.analyse`. Le test final
(`recherche.final`) a été lancé une fois ; son résultat est dans `FINAL_UTILISE.txt`.

## Données mises de côté (23 décembre 2024 - 18 décembre 2026)
| | Par an | Sharpe | Pire baisse |
|---|---|---|---|
| Candidate V5 | -1,9 % | -0,24 | 8,9 % |
| Panier des mêmes marchés | +1,4 % | +0,17 | 17,5 % |
| Acheter et garder BTC | -31,9 % | -0,66 | 64,7 % |
| Earn (fixé d'avance) | +4,0 % | | |

Conditions : plus de 4 % par an **non** ; mieux que le panier **non** ; mieux que le BTC oui.

## Construction (2008 - 2024, nette)
| | Par an | Sharpe | Pire baisse |
|---|---|---|---|
| V1 (12 mois) | -14,4 % | -0,95 | 94 % |
| V2 (référence académique) | -11,5 % | -0,89 | 89 % |
| V3 (achats seulement) | -5,2 % | -0,50 | 64 % |
| V4 (moyenne 200 j) | -14,0 % | -0,88 | 93 % |
| V5 (témoin sans ajustement à la volatilité) | -2,1 % | -0,22 | 50 % |
| Panier à parts égales | +6,6 % | +0,55 | 34 % |
| BTC (depuis août 2017) | +53 % | +0,96 | 83 % |

- Test glissant 2011-2024 : V5 choisie chaque année (la moins perdante) ; -2,3 %/an contre +7,6 % pour
  le panier.
- Candidate V5 : perdante 13 années sur 17 ; 5 meilleurs mois +38 %, tous les autres -70 %.
- Seules les cryptos (achats seulement) rapportent : +37 % cumulés ; actions, obligations, matières
  premières, devises et immobilier perdent.
- Sharpe dégonflé (114 essais au registre) : 0,00.

## La cause principale : le coût de détention
| V5, 2008-2024 | Par an | Sharpe |
|---|---|---|
| Frais et financement (réglage du robot, 0,02 % par jour) | -2,1 % | -0,22 |
| Frais doublés | -2,4 % | -0,26 |
| Sans financement (institutionnel) | +2,4 % | +0,34 |
| Sans aucun coût | +2,8 % | +0,38 |

Même sans aucun coût, V5 reste sous le panier (+6,6 %, Sharpe 0,55).

## Contrôles
- Regard vers l'avenir : poids identiques avec l'historique coupé à 3 dates.
- Survie : les 25 fonds ont été choisis aujourd'hui (biais favorable à la règle) ; les cryptos sont les
  5 plus échangées de l'année précédente, délistées comprises.

## Écarts au protocole et limites
- Après le premier calcul de construction, deux cotations fausses d'un fonds (CPER, 2014 et 2015) ont
  été retirées ; les chiffres ont bougé de 0,1 à 0,3 point, le choix de V5 est inchangé.
- Les contrôles « volatilité 30 et 90 séances » ne disent rien : V5 n'utilise pas la volatilité.
  Rééquilibrage hebdomadaire : -1,5 %/an.
- Le taux de financement n'a pas été vérifié sur les tarifs actuels de Capital.com.
- La version académique (V2) n'a pas été testée sur les données mises de côté : la règle de choix ne
  l'a pas désignée.
- Une crypto délistée sort au dernier prix connu (favorable à la règle).
- Avec 100 $ : position médiane 2,7 $ sur 25 marchés à la fois, inexécutable chez Capital.com.
- Ce résultat ne dit pas que le suivi de tendance n'existe pas : il dit qu'il ne paie pas avec ces
  coûts, ces instruments et ce capital.
