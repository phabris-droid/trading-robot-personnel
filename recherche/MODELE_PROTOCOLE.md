# Modèle entraîné sur toutes les cryptos : protocole (21 décembre 2026, avant calcul)

- **Ce que fait le modèle** : devant un signal de cassure en 1 jour, il prédit son résultat en R et ne
  garde que ceux dont la prédiction est positive. Il ne peut que refuser un signal.
- **Apprentissage** : les signaux de TOUTES les paires USDT, délistées comprises. Nouveauté par rapport
  aux essais E05 à E11, qui n'avaient que des survivantes.
- **Informations** : connues à la clôture du signal seulement.
- **Deux modèles, réglages repris de `ml3`, aucun ajustement** : arbres boostés, régression linéaire.
- **Test glissant** : pour chaque année 2020-2026, apprentissage sur les trades terminés avant le
  1er janvier, puis test sur l'année, sur les 16 cryptos les plus échangées de l'année précédente.
- **Succès**, pour un même modèle, tout à la fois :
  1. moyenne gardée supérieure à la moyenne sans modèle, hasard < 0,025 (tirage par blocs d'un mois) ;
  2. gain du portefeuille (100 $, 1 $ risqué, 2 places) supérieur à celui sans modèle et à 4 $ par an ;
  3. moyenne positive avec frais doublés ;
  4. meilleur que sans modèle aussi sur 2025-2026.
- **Sinon rejeté**, sans autre modèle. 2025-2026 n'est pas vierge : déjà regardé.

## Résultat (21 décembre 2026) : REJETÉ

10 496 signaux de 537 cryptos pour apprendre ; 878 signaux testés, 2020-2026.

| | Signaux | Moyenne | Frais doublés | 2025-2026 | Portefeuille | Pire baisse |
|---|---|---|---|---|---|---|
| Sans modèle | 878 | +0,163 R | +0,139 | +0,130 | +6,1 $/an | 12,0 $ |
| Arbres boostés | 384 | +0,186 R | +0,160 | +0,291 | +4,0 $/an | 8,7 $ |
| Linéaire | 384 | +0,152 R | +0,129 | +0,187 | +1,7 $/an | 12,9 $ |

Hasard de l'écart avec « sans modèle » : 0,37 et 0,55 (il fallait moins de 0,025). Les arbres boostés
font un peu mieux par trade et baissent moins, mais l'écart est compatible avec le hasard et le
portefeuille gagne moins. Le modèle n'est ni enregistré ni branché au robot.
