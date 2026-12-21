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
