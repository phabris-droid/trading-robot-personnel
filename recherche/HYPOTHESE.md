# Hypothèse de recherche : suivi de tendance diversifié en bougies journalières

Écrit le 21 décembre 2026, **avant tout calcul**. Ce fichier n'est plus modifié après son commit ; les
écarts éventuels sont notés dans le compte rendu.

## 1. Hypothèse
Acheter ce qui a monté et vendre ce qui a baissé sur les derniers mois (momentum en série temporelle),
sur beaucoup de marchés à la fois, avec le même risque par marché, rapporte après frais plus qu'un
panier simplement détenu, à risque égal.

## 2. Raison économique, et qui perd en face
- Les investisseurs intègrent lentement une nouvelle information, puis suivent le mouvement.
- Des acteurs vendent ou achètent pour d'autres raisons que le profit : banques centrales,
  entreprises qui se couvrent, fonds qui rééquilibrent, vendeurs forcés. Ils paient une partie de la
  tendance à ceux qui la suivent.
- Les perdants attendus : ceux qui vendent trop tôt les gagnants, gardent les perdants, ou parient sur
  un retour à la moyenne pendant une longue tendance.
- Risque contraire : la règle perd dans les marchés sans direction et les retournements brusques.

## 3. Travaux de référence, et leurs limites
- Moskowitz, Ooi, Pedersen (2012, Journal of Financial Economics), « Time series momentum » : 58
  contrats à terme (actions, devises, matières premières, obligations) ; les rendements de 1 à 12 mois
  persistent, puis se retournent en partie. Données jusqu'en 2009, sans frais de particulier.
- Hurst, Ooi, Pedersen (AQR, 2014 puis 2017), « A century of evidence on trend-following » : 67
  marchés depuis 1880 ; Sharpe net d'environ 0,77 dans la version 2014 (frais simulés). Simulation
  rétrospective, écrite par un gérant qui vend ce produit.
- Kim, Tse, Wald (2016, Journal of Financial Markets) : le gain vient surtout de la taille ajustée à la
  volatilité ; sans elle, la règle ne fait guère mieux qu'acheter et garder.
- Huang, Li, Wang, Zhou (« Time series momentum: is it there? ») : marché par marché, la preuve est
  faible ; la statistique d'ensemble est gonflée.
- Liu, Tsyvinski (2021, Review of Financial Studies) : momentum fort sur les cryptos.
- Constat général : les résultats publiés portent sur des institutionnels (coûts bas, levier) et sur des
  périodes antérieures ; le suivi de tendance a été nettement plus faible dans les années 2010.

## 4. Marchés (30)
- 25 fonds cotés (prix ajustés des dividendes, Yahoo Finance) :
  actions SPY QQQ IWM EFA EEM EWJ ; obligations TLT IEF LQD HYG TIP ; matières premières GLD SLV DBC
  USO UNG DBA CPER ; devises FXE FXB FXY FXA FXC FXF ; immobilier VNQ.
- 5 cryptos : les 5 plus échangées en USDT sur Binance **l'année civile précédente**, délistées
  comprises, hors stablecoins.
- Un marché entre quand il a 252 séances d'historique. Calendrier : séances de New York.

## 5. Période et données mises de côté
- Construction : du 1er janvier 2007 au 21 décembre 2024.
- **Mis de côté : du 22 décembre 2024 au 21 décembre 2026**, utilisé une seule fois, à la fin.
- Honnêteté : cette période n'est pas totalement vierge. Les cryptos 2025-2026 ont été regardées à
  l'étape 5, et l'auteur a des connaissances générales sur les marchés récents (l'or par exemple).
  Aucun test de cette règle n'a été fait dessus, ni sur les 25 fonds.

## 6. Règles exactes
- Décision à la clôture de la dernière séance du mois ; exécution à la clôture de la séance suivante.
- Volatilité : écart-type à pondération exponentielle (centre de masse 60 séances), annualisé sur 252.
- Poids d'un marché = signal x min(40 % / volatilité, plafond) / nombre de marchés disponibles.
  Plafond : 5 pour les fonds, 1 pour les cryptos (pas de levier). Exposition brute totale limitée à 3.
- Les cryptos ne sont jamais vendues à découvert.
- Frais et glissement sur chaque changement de poids : 0,05 % (fonds, assimilés à des CFD), 0,15 %
  (cryptos). Financement : 0,02 % par jour sur la valeur de toute position en fonds, achat ou vente
  (réglage `financing_daily` du robot pour Capital.com). Aucun intérêt sur l'argent dormant.

## 7. Cinq variantes, pas une de plus
| Nom | Signal | Taille |
|---|---|---|
| V1 | signe du rendement sur 252 séances | volatilité |
| V2 (référence académique) | moyenne des signes sur 21, 63 et 252 séances | volatilité |
| V3 | V2, achats seulement | volatilité |
| V4 | au-dessus ou en dessous de la moyenne 200 séances | volatilité |
| V5 (témoin) | V2 | égale en valeur (1 / nombre de marchés) |

**Test glissant** : chaque 1er janvier à partir de 2011, la variante au meilleur Sharpe net sur tout le
passé est appliquée l'année suivante. **La seule candidate testée sur les données mises de côté** est
celle que cette même règle désigne avec les données jusqu'au 21 décembre 2024.

Contrôles de sensibilité, jamais éligibles : volatilité sur 30 et sur 90 séances, rééquilibrage
hebdomadaire ; frais doublés ; financement nul.

## 8. Références
1. Acheter et garder du BTC.
2. Panier des mêmes marchés à parts égales, rééquilibré chaque mois, détenu au comptant (frais, pas de
   financement).
3. Earn : 4 % par an (haut de la fourchette constatée, fixé d'avance).

## 9. Règle de rejet, fixée d'avance
Sur les données mises de côté, après frais, la candidate doit à la fois :
1. rapporter plus de 4 % par an ;
2. avoir un Sharpe supérieur à celui du panier ;
3. avoir un Sharpe supérieur à celui du BTC.

Une seule condition manquée : **hypothèse rejetée**, sans nouvelle variante.
Même réussie, deux ans ne suffisent pas à prouver l'effet.
