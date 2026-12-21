# Piste 1 : portage sur le financement des contrats perpétuels (neutre au prix)

Écrit le 21 décembre 2026, avant tout calcul. Non modifié ensuite ; les écarts sont notés au compte rendu.

## Hypothèse
Acheter une crypto au comptant et vendre le même montant en contrat perpétuel encaisse le « taux de
financement » sans dépendre du prix, et rapporte après frais plus qu'Earn.

## Raison économique : qui paie, et pourquoi
Les particuliers qui veulent être acheteurs avec levier, surtout en hausse, paient les vendeurs à
découvert pour tenir leur position. Peu de capital fait l'opération inverse, qui demande deux comptes,
de la marge et supporte le risque de la plateforme.

## Travaux de référence et limites
- Schmeling, Schrimpf, Todorov, « Crypto carry » (BIS WP 1087, 2023, révisé 2025) : portage moyen
  supérieur à 10 % par an ; il annonce des krachs ; le côté vendeur peut être liquidé.
- He, Manela, Ross, von Wachter, « Fundamentals of perpetual futures » (arXiv 2212.06888) : l'écart
  comptant-perpétuel n'est pas un arbitrage sans risque (pas d'échéance).
- Limites : résultats portant surtout sur 2020-2023 ; depuis 2024, beaucoup de capital (fonds,
  stablecoins adossés au portage) fait cette opération et la comprime ; risque de perte de la
  plateforme (FTX, 2022) absent des prix.

## Données (publiques, data.binance.vision, délistées comprises)
Taux de financement réels et bougies 1 jour des perpétuels USDT ; bougies 1 jour au comptant.
Construction : 8 janvier 2020 - 31 décembre 2024. **Mis de côté : 1er janvier 2025 - 30 novembre 2026**
(dernier mois complet). Les prix comptant de cette période ont déjà été vus ; les taux de financement,
jamais.

## Règles
- Décision le dimanche à la clôture (UTC), exécution à la clôture du lundi.
- Chaque position : même montant acheté au comptant et vendu en perpétuel, **sans levier** (marge égale
  au montant vendu). Le capital se partage donc en deux : 100 $ = 50 $ comptant + 50 $ de marge.
- L'argent non placé ne rapporte rien.
- Frais par sens : comptant 0,10 %, perpétuel 0,05 %, glissement 0,02 % par jambe (BTC, ETH) et
  0,05 % (autres). Test avec frais et glissement doublés.
- Liquidation : si le plus haut du perpétuel dépasse 1,9 fois la clôture du début de semaine, la vente
  est soldée à ce niveau et l'achat à la clôture du jour.
- Résultat : financement encaissé (ou payé) + écart entre rendement comptant et perpétuel - frais.

## Quatre variantes
| Nom | Marchés | Condition d'entrée |
|---|---|---|
| V1 | BTC et ETH | toujours placé |
| V2 | BTC et ETH | financement des 7 derniers jours > 10 % par an |
| V3 | les 5 au plus fort financement (7 jours) parmi les 20 plus échangées (30 jours) | financement > 0 |
| V4 | comme V3 | financement > 10 % par an |

Candidate : le meilleur rendement net en construction parmi les variantes dont la pire baisse ne
dépasse pas 10 %.

## Succès et échec (fixés d'avance)
- Si la candidate ne dépasse pas **5 % par an** en construction : rejet, sans ouvrir les données mises de
  côté.
- Sur les données mises de côté, tout à la fois : plus de 5 % par an net (haut de la fourchette Earn),
  pire baisse de 10 % au plus, rendement positif avec frais doublés. Sinon : **rejetée**, sans nouvelle
  variante.
