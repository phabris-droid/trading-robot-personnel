# Modèle avec de nouvelles données : protocole (21 décembre 2026, avant calcul)

Recherche seulement (le robot interdit l'apprentissage automatique : rien n'y est branché). Demande du
propriétaire, qui lève l'arrêt des recherches décidé après la piste 3.

- **Ce que fait le modèle** : devant un signal de cassure en 1 jour, il prédit son résultat en R et ne
  garde que les signaux à prédiction positive. Il ne peut que refuser.
- **Nouveau** : des informations que les prix ne contiennent pas, toutes connues à la clôture du signal.
  1. Flux d'ordres de la crypto et de BTC : part des achats agressifs, nombre de trades, taille moyenne.
  2. Financement des perpétuels (crypto et BTC), moyenne des 7 jours précédents.
  3. Positions ouvertes et ratios acheteurs/vendeurs des perpétuels (depuis septembre 2020).
  4. Indice public « peur et avidité » (alternative.me).
  5. Quantité de stablecoins en circulation (DefiLlama), variation sur 30 jours.
- **Apprentissage** : les signaux de toutes les paires USDT, délistées comprises.
- **Deux modèles, mêmes réglages que le protocole précédent, aucun ajustement** : arbres boostés,
  régression linéaire. Chacun est aussi entraîné avec les seuls prix, comme témoin.
- **Test glissant** : pour chaque année 2021-2026, apprentissage sur les trades terminés avant le 1er
  janvier, test sur les 16 cryptos les plus échangées de l'année précédente.
- **Succès**, pour un même modèle, tout à la fois :
  1. moyenne gardée supérieure à « sans modèle », hasard < 0,025 (blocs d'un mois) ;
  2. portefeuille (100 $, 1 $ risqué, 2 places) meilleur que « sans modèle » et que 4 $ par an ;
  3. rapport gain / pire baisse meilleur que « sans modèle » ;
  4. moyenne positive avec frais doublés ;
  5. meilleur que « sans modèle » sur 2025-2026 ;
  6. meilleur portefeuille que le même modèle avec les seuls prix.
- **Sinon rejeté**, sans autre modèle ni réglage. 2025-2026 n'est pas vierge (déjà regardé plusieurs
  fois) : un succès n'autoriserait qu'un essai à blanc, jamais le réel.
