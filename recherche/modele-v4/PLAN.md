# Modèle v4 — Plan d'entraînement (écrit AVANT tout calcul)

Recherche seulement. Le robot en ligne, ses stratégies, ses réglages et
`docs/CRITERES_ESSAI_A_BLANC.md` ne changent pas. Aucun ordre réel, aucune clé lue, aucun push.
L'apprentissage automatique reste INTERDIT dans le robot (CLAUDE.md, règle 8) : ce plan ne peut
aboutir qu'à une proposition d'essai à blanc séparé, jamais à une mise en réel.

Ce fichier est inscrit au registre (essai E19) et commité AVANT le premier calcul. Toute
modification ultérieure est interdite : un changement = un nouvel essai, déclaré comme tel.
Aucun calcul n'a été fait à ce jour : pas même le nombre de signaux de la règle sur 2020-2024.

## 1. Question et hypothèse

**Question.** Parmi les trades que la règle de cassure en 1 jour propose, des données hors prix
(financement, intérêt ouvert, base spot/perpétuel, ordres des preneurs, flux vers les plateformes,
valorisation et activité on-chain) permettent-elles de repérer à l'avance ceux qui perdent ?

**Hypothèse (avant calcul).** Quand les acheteurs à levier sont déjà nombreux (financement et
intérêt ouvert élevés, base élevée) ou que la valorisation on-chain est extrême, une cassure est
plus souvent un piège : la probabilité de gagner baisse. À l'inverse, une cassure avec des
preneurs acheteurs et une tendance de fond saine réussit plus souvent. Le modèle ne propose jamais
un trade : il ne peut que refuser ou réduire un trade déjà proposé par la règle.

**Ce qui est attendu honnêtement.** Les essais précédents (modèle sur les prix, financement en
filtre) ont échoué. L'échantillon sera petit (quelques centaines de signaux) : le risque principal
est de prendre du bruit pour un signal. Le plan est écrit pour que ce bruit soit rejeté.

## 2. Règle de base (inchangée)

Cassure en 1 jour du robot : plus haut 20 j, ATR > 0,8 × sa moyenne 50 j, stop 2 ATR, objectif
4 ATR, sortie sur clôture sous le plus bas 10 j, stop suiveur dès 1 R. Rejeu par
`research.experiments.controle_desk.rejouer` (frais et glissement du robot).
Portefeuille : 100 $, 1 $ risqué par trade, 2 positions au plus (`suivi.prendre`).
Univers : les 16 paires USDT les plus échangées de l'année civile précédente, délistées comprises
(`recherche/financement/reference.univers_annuel`). Décision à 00:00 UTC, sur la bougie close.

## 3. Étiquettes (méthode des trois barrières, identiques aux sorties réelles)

Pour chaque signal, on rejoue le trade exactement comme le robot : barrière basse = stop (2 ATR,
puis stop suiveur), barrière haute = objectif 4 ATR, barrière de durée = sortie sur clôture sous
le plus bas 10 j. Frais, écart et glissement du robot inclus.
**Étiquette = 1 si le gain net du trade est > 0 (en R), sinon 0.**
Plafond de sécurité : 90 jours (le trade est soldé à la clôture du 90e jour). Le nombre de trades
atteignant ce plafond sera publié ; il ne sert qu'à borner les purges.
Les trades encore ouverts à la fin du dernier jour de la fenêtre sont écartés des étiquettes
(pas d'issue connue), comme dans la confirmation de la règle.

## 4. Variables (14 au plus, figées maintenant)

Toutes calculées avec les décalages de `decalage.py` : jamais une valeur avant sa publication.
Prix, perpétuel, intérêt ouvert, ratios : jour D. Financement : règlements strictement avant la
décision. On-chain : jour D-1.

| # | Variable | Raison économique |
|---|---|---|
| 1 | financement moyen par jour sur 7 j de la crypto | coût payé par les acheteurs à levier : foule d'acheteurs = risque de liquidations |
| 2 | financement moyen sur 7 j de tout l'univers | humeur globale du marché à levier |
| 3 | variation de l'intérêt ouvert sur 7 j (log) | du levier s'ajoute : une cassure portée par le levier est fragile |
| 4 | base perpétuel/comptant, moyenne 3 j | prime payée pour être acheteur à levier |
| 5 | ratio acheteurs/vendeurs agressifs (preneurs), moyenne 3 j | pression réelle des ordres au marché |
| 6 | flux nets BTC+ETH vers les plateformes sur 7 j, en % de l'offre sur plateformes | argent qui arrive pour vendre (hausse) ou qui part en conservation (baisse) ; signal global seulement (2 actifs) |
| 7 | MVRV de la crypto (log) | valorisation : très haut = beaucoup de gains latents à vendre |
| 8 | MVRV de BTC (log) | valorisation du marché entier |
| 9 | activité du réseau : adresses actives 7 j / 90 j (log) | adoption réelle derrière le mouvement de prix |
| 10 | volatilité : ATR / clôture | risque : une cassure dans un marché très agité réussit autrement |
| 11 | ATR / moyenne de l'ATR sur 50 j | intensité de l'accélération (déjà > 0,8 par la règle) |
| 12 | tendance de fond : clôture / moyenne 200 j − 1 | cassure dans le sens de la tendance longue |
| 13 | force de la cassure : (clôture − plus haut 20 j) / ATR | cassure franche ou limite |
| 14 | tendance de BTC : clôture BTC / moyenne 200 j − 1 | phase du marché |

Valeurs absentes (trous, cryptos sans MVRV ou sans activité) : régression logistique = médiane de
l'entraînement, sans indicateur d'absence ; gradient boosting = gestion native des valeurs
absentes. Aucune variable n'est ajoutée, retirée ou transformée après coup.

## 5. Modèles

- **M1 — régression logistique** régularisée (L2), variables standardisées sur l'entraînement.
  C ∈ {0,01 ; 0,1 ; 1}. (3 combinaisons)
- **M2 — gradient boosting peu profond** (`HistGradientBoostingClassifier`, scikit-learn) :
  profondeur 2, pas 0,03, `min_samples_leaf` ∈ {30 ; 60}, `max_iter` ∈ {50 ; 100 ; 200},
  régularisation L2 = 10, graine 20261221. (6 combinaisons)

Total 9 combinaisons (≤ 10), toutes inscrites au registre. Aucun autre modèle, aucun autre réglage.
Le choix de la combinaison, à chaque ré-entraînement, se fait uniquement sur l'entraînement, par
la perte logarithmique de la validation croisée purgée (§6) ; jamais sur la période de test.

## 6. Validation

- **Validation croisée purgée avec embargo** (dans l'entraînement seulement) : 5 blocs
  chronologiques ; on retire de l'entraînement tout trade dont la durée [entrée, sortie] touche le
  bloc de validation, plus un embargo de 10 jours après le bloc.
- **Walk-forward sur 2020-2024** : le modèle est ré-entraîné chaque 1er janvier avec tout le passé
  (même purge de 10 jours avant la coupure). Années de test : **2022, 2023, 2024** (2020-2021 ne
  servent qu'à l'entraînement initial : le financement et l'intérêt ouvert ne sont pas complets
  avant fin 2021). Les prédictions de test n'ont jamais vu leur propre année.
- **2025-2026 : jamais touché dans cette recherche.**

## 7. Utilisation de la probabilité

Seuil de base b = taux de trades gagnants de l'entraînement du moment (fixé, jamais ajusté).
- **Politique A — accepter/refuser** : le trade est accepté si p ≥ b, sinon refusé. Un trade refusé
  libère sa place pour le signal suivant (même règle `prendre`, 2 positions).
- **Politique B — accepter et ajuster la taille** : comme A, avec un risque de
  1 $ × borne(p / b ; 0,5 ; 1,5) par trade accepté. Le plafond de risque total du portefeuille
  n'est pas relevé : une taille qui dépasserait la marge disponible est coupée.

4 configurations testées : M1-A, M1-B, M2-A, M2-B. Configuration principale : M1-A.

## 8. Critères de succès (écrits maintenant ; TOUS requis, pour M1-A ou la configuration testée)

Mesures sur les prédictions de test 2022-2024 réunies, en dollars sur 100 $, par an et en %.
Référence = la règle seule sur les mêmes jours, mêmes frais.

1. **Gain.** Gain total ET rapport gain par an / pire baisse du modèle > ceux de la règle seule,
   frais normaux ET frais doublés.
2. **Hasard.** On retire au hasard (10 000 tirages, graine fixée) le même nombre de trades des
   signaux de la règle : le modèle doit battre au moins 95 % des tirages, sur le gain total ET sur
   le rapport gain/baisse.
3. **Calibration.** Score de Brier meilleur que la probabilité constante (taux moyen de
   l'entraînement) ; pente de calibration (régression du résultat sur le logit de p) entre 0,7 et
   1,3 ; courbe de fiabilité en 5 tranches publiée.
4. **Stabilité.** Gain du modèle ≥ gain de la règle dans au moins 2 des 3 années de test ET dans
   les deux phases de marché (BTC au-dessus / au-dessous de sa moyenne 200 j à la décision).
5. **Significativité corrigée.** Bootstrap par blocs mensuels de l'écart de gain modèle − règle
   (`stats.chance_par_blocs`), puis `stats.p_corrigee` avec le nombre TOTAL de variantes du registre
   après E19 (138) ; p corrigée < 0,10 (même seuil que les critères figés de l'essai à blanc).
6. **Mieux qu'Earn.** Gain annuel après frais doublés > 5 $/an sur 100 $ (Earn : 2 à 5 %/an), et
   comparaison publiée avec acheter-et-garder BTC et la règle seule.
7. **Taille d'échantillon.** Au moins 300 signaux étiquetés sur 2020-2024 et 100 en test. Sinon :
   « non concluant » = rejet.
8. **Fuite de données (étape 3).** Permutation des variables : pour chaque variable importante,
   on exige une explication économique cohérente avec le §4. Test de fuite : on ajoute 2 jours de
   décalage supplémentaires à toutes les variables on-chain et on relance sans rien changer ;
   si l'avantage du modèle disparaît (critère 1 non tenu), le résultat est déclaré contaminé par
   des données futures et **le test est invalide** (= rejet).

**Si un seul critère manque : rejet, fin de la recherche, aucune variante pour sauver l'échec.**

## 9. Registre et variantes comptées

Essai E19, **13 variantes nouvelles** : 4 configurations (M1-A, M1-B, M2-A, M2-B) + 9 combinaisons
d'hyperparamètres. Le registre passe de 125 à **138** variantes. Le résultat sera ajouté en
fin de registre comme ligne séparée (« E19-résultat », 0 variante) : une ligne existante n'est
jamais modifiée.

## 10. Reproductibilité (étape 4)

On enregistre dans `recherche/modele-v4/resultats/` : le modèle ajusté de chaque année, la liste
des signaux et étiquettes d'entraînement, les paramètres choisis, les versions des bibliothèques,
l'empreinte sha256 de tous les fichiers de données (`MANIFESTE_DONNEES.json`) et celle du code
(`git rev-parse HEAD` + hachage des fichiers du dossier). Graine unique : 20261221.

## 11. Limites déjà connues

- Licence Coin Metrics Community : CC BY-NC 4.0 (non commercial). Toute utilisation réelle des
  variables on-chain exigerait leur accord ou un abonnement payant.
- Révisions rétroactives des données on-chain et étiquetage des adresses de plateformes :
  risque de fuite que le décalage ne supprime pas entièrement (d'où le critère 8).
- Intérêt ouvert absent en 2020 et en grande partie en 2021 ; on-chain incomplet en 2023-2024
  (moins de 56 % de l'univers).
- Peu d'années de test (3) et peu de trades : la puissance statistique est faible ; un « non
  concluant » est une réponse possible et sera dit comme tel.
