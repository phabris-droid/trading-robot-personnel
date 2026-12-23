# Critères de l'essai à blanc de la cassure en 1 jour

**Ce document ne doit plus être modifié à partir du 22 décembre 2026 à 00:00 UTC**, début du comptage.
Toute modification ultérieure annule l'essai, qui repart de zéro.

## 1. Ce qui est testé (figé)

- Règle : cassure en bougies d'un jour, réglages actuels de `config/config.yaml` (plus-haut 20 jours,
  stop 2 ATR, objectif 4 ATR, sortie plus-bas 10 jours, stop suiveur), achat seul, frais, écart et
  glissement compris.
- Marchés : BTC, ETH, SOL, XRP, ZEC, BNB, DOGE, NEAR, SUI, PEPE, TRX, ADA, TAO, WLD, UNI, ENA (contre
  USDT). Liste arrêtée le 21 décembre 2026 ; une crypto délistée reste comptée.
- Portefeuille fictif : 100 $, 1 $ risqué par trade, 2 positions au plus.
- Mesure : `python -m research.experiments.suivi`. Seuls comptent les signaux postérieurs au gel et les
  trades fermés.
- Aucun réglage, aucune crypto, aucune règle ne change pendant l'essai.

## 2. Durée minimale

| Point de lecture | Quand | Ce qu'on a le droit de décider |
|---|---|---|
| Intermédiaire | au moins 100 trades fermés **et** 12 mois | abandonner ou continuer, jamais passer en réel |
| Final | 400 trades fermés, ou le 31 décembre 2029 | succès, non démontré ou abandon |

Repère : environ 120 signaux par an.

## 3. Succès (toutes les conditions, au point final)

1. Gain moyen après frais d'au moins +0,05 R par trade.
2. t d'au moins 2 et probabilité de hasard (blocs d'un mois) inférieure à 0,10.
3. Gain moyen encore positif avec les frais doublés.
4. Baisse maximale du portefeuille fictif de 10 $ au plus (la limite de 10 % du propriétaire).
5. Gain du portefeuille supérieur à 5 $ par an (repère Earn, fixé ici pour ne pas le choisir après coup).
6. Rapport gain / baisse maximale meilleur que celui d'acheter-et-garder BTC sur la même période.

## 4. Abandon (une seule condition suffit, à tout moment après le gel)

- Baisse maximale du portefeuille fictif supérieure à 20 $.
- Gain moyen nul ou négatif à partir de 100 trades fermés.
- Au point final : gain annuel du portefeuille inférieur à 5 $.

## 5. Décision prévue dans chaque cas

| Cas | Décision |
|---|---|
| Succès | Le propriétaire peut autoriser le réel avec 100 $ au plus. Rien n'est automatique. |
| Abandon | La piste est fermée. Pas de réglage « de rattrapage » sur les mêmes données. L'argent reste en Earn. |
| Baisse entre 10 et 20 $ | L'essai continue à blanc ; le réel est exclu, même si les autres conditions sont remplies. |
| Ni succès ni abandon au point final | « Non démontré » : pas de réel, essai arrêté. |
| Résultat intermédiaire positif | On continue. Aucun argent réel. |

## 6. Essai mécanique du VPS (séparé)

L'essai `essai-blanc` du VPS (BTC, ETH, SOL) vérifie que le code exécute comme le test. Il ne prouve
rien sur la rentabilité et ses trades ne s'ajoutent pas au compte ci-dessus.

- Réussi : 3 mois et au moins 5 trades sans écart inexpliqué dans `ecarts.csv`.
- Échec : un écart inexpliqué. On corrige, avec un test, et ce compteur repart de zéro.

## 7. Limites connues avant de commencer

- La condition 2 est exigeante : si le vrai gain est de +0,09 R, il faudrait environ 1 360 trades. L'essai
  a donc de fortes chances de finir « non démontré », même si la règle est un peu bonne.
- Les cryptos montent et descendent ensemble : 400 trades valent moins que 400 observations indépendantes.
