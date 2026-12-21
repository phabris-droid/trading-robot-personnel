# Modèle v4 — Résultat de l'étape 3 : REJETÉ

Plan appliqué tel qu'écrit (PLAN.md, commit ce131b4), rien de plus, aucune variante. Données
jusqu'au 31/12/2024 : 2025-2026 n'a jamais été lu. Résultats complets : `resultats/RESULTATS.json`.

## Échantillon
694 signaux étiquetés sur 2020-2024 (172, 158, 66, 148, 150 par année), dont 364 en test (2022-2024).
Aucun trade n'atteint le plafond de 90 jours (durée maximale 49 j). Valeurs absentes : intérêt ouvert
45 %, preneurs 47 %, MVRV de la crypto 44 %, activité du réseau 37 %.

## Résultat en dollars sur 100 $ (test 2022-2024, 3 ans)
| | gain total | par an | pire baisse | gain/an ÷ baisse | frais doublés |
|---|---|---|---|---|---|
| Règle seule | +22,7 $ | +7,6 $ | 8,6 $ | 0,88 | +20,1 $ |
| M1-A (logistique, accepter/refuser) | +27,0 $ | +9,0 $ | 7,9 $ | 1,14 | +24,5 $ |
| M1-B (logistique + taille) | +30,3 $ | +10,1 $ | 8,7 $ | 1,16 | +27,4 $ |
| M2-A (boosting, accepter/refuser) | −4,1 $ | −1,4 $ | 14,4 $ | −0,10 | −5,6 $ |
| M2-B (boosting + taille) | −3,9 $ | −1,3 $ | 15,6 $ | −0,08 | −5,5 $ |
| Acheter-et-garder BTC | +102,5 $ | +34,2 $ | 69,1 $ | 0,49 | — |
| Earn 2 à 5 %/an | +6 à +15 $ | +2 à +5 $ | 0 | — | — |

(Le gain en % sur 100 $ est le même nombre.)

## Critères (tous requis)
| Critère | M1-A | M1-B | M2-A | M2-B |
|---|---|---|---|---|
| 1 Gain et gain/baisse > règle, frais normaux et doublés | oui | oui | non | non |
| 2 Bat ≥ 95 % des retraits au hasard | **non** (83 % / 87 %) | **non** (79 % / 88 %) | non (3 %) | non (3 %) |
| 3 Calibration (Brier < constante, pente 0,7-1,3) | **non** (pente −0,10) | **non** | non (−0,66) | non |
| 4 Stabilité (2 années sur 3 et les 2 phases) | non | oui | non | non |
| 5 p corrigée (138 variantes) < 0,10 | **non** (p = 0,29 → 1,0) | non (0,19 → 1,0) | non | non |
| 6 Plus de 5 $/an, frais doublés | oui | oui | non | non |
| 7 Échantillon (≥ 300 / ≥ 100) | oui | oui | oui | oui |
| 8 Test de fuite (2 jours de décalage en plus) | oui | oui | non | non |

**Verdict : REJET. Aucune configuration ne passe tous les critères.** Fin de la recherche ; pas de variante.

## Ce que montrent les chiffres
- Le petit gain de la logistique (+4 à +8 $ sur 3 ans) est du bruit : pour les cinq tranches de
  probabilité prévue (de 38 % à 67 %), le taux réel de trades gagnants est plat (45 %, 44 %, 50 %, 44 %,
  43 %). Le modèle ne sait pas distinguer les bons trades des mauvais ; la pente de calibration est
  négative (−0,10) et son Brier (0,265) est PIRE que de ne rien savoir (0,251).
- Le boosting fait pire que la règle seule (−4 $ contre +23 $) : il refuse trop de bons trades.
- Le gain de M1 vient presque entièrement de 2024 (+9,8 contre +4,0 $) ; en 2023 il fait moins bien que la règle
  (18,6 contre 20,1 $) et en 2022 il fait pareil.
- La règle seule reste modeste : +7,6 $/an, pire baisse 8,6 $. BTC acheté-et-gardé fait +102 $ sur la
  même période (avec une baisse de 69 $).

## Fuite de données
Le test critère 8 (2 jours de décalage en plus sur l'on-chain) ne change pas le résultat de la logistique :
pas de signe de fuite. Importance par permutation (logistique) : intérêt ouvert (0,010), preneurs (0,009), puis
des valeurs proches de zéro. Ces deux variables ne viennent pas de l'on-chain (jour D connu à minuit) ;
elles ne produisent pourtant aucun pouvoir de prédiction réel (pente négative). Le test n'est donc pas
invalidé : il est simplement négatif.

## Notes d'implémentation (à lire pour reproduire)
- Politique B : taille = borne(p/b ; 0,5 ; 1,5), coupée pour qu'une position n'augmente pas au-delà de
  50 $ de valeur (capital / 2 places) ; elle n'est jamais réduite en dessous de 1 si la règle seule dépasse déjà ce plafond.
- Critère 5 : écart mensuel de gain réalisé (modèle − règle), 36 blocs, 50 000 rééchantillonnages.
- Critère 4 : gains réalisés par année de sortie et par phase (BTC au-dessus ou au-dessous de sa moyenne 200 j).
- Critère 8 : relance complète avec `resultats/jeu_v4_retard3.csv`.
- Sortie complète du calcul : `resultats/sortie_entrainement.txt` (avertissements sklearn sur `C`, sans effet).
- Graine 20261221. Modèles ajustés : `resultats/modeles_M1.joblib`, `resultats/modeles_M2.joblib`.
