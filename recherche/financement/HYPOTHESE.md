# Piste 3 — Le financement des perpétuels comme filtre de la cassure en 1 jour

Recherche seulement. Aucun contrat à terme n'est acheté ni vendu : le financement est lu comme une
information publique. Le robot, ses stratégies et ses réglages ne changent pas.

## Étape préalable (écrite avant le calcul)

La cassure en 1 jour SEULE sur 2025-01-01 → 2026-11-30.

- Univers principal : les 16 paires USDT les plus échangées de l'année civile précédente
  (délistées comprises) : 2024 pour 2025, 2025 pour 2026.
- Portefeuille : 100 $, 1 $ risqué par trade, 2 positions au plus. Positions encore ouvertes au
  30/11/2026 comptées au dernier prix. Baisse maximale mesurée jour par jour, positions ouvertes
  comprises.
- Frais et glissement du robot, puis frais doublés.
- **Arrêt de la piste si le gain total après frais est nul ou négatif.**

Honnêteté sur les données : 2025-2026 n'est PAS vierge. La règle en 1 jour y a déjà été mesurée
(étape 5 de la revue, avec toutes les années confondues) et le financement de BTC et ETH y a été
lu pour la piste 1. « Mis de côté » veut seulement dire : aucun filtre n'y a jamais été essayé.

Résultat de l'étape préalable : **+9,6 $ au total (+5,0 $/an), baisse maximale 6,1 $**, 60 trades
pris. Pas d'arrêt.

## Hypothèse et raison économique

Le financement est payé par les acheteurs à effet de levier aux vendeurs quand il est positif.
- Très élevé : la place est pleine d'acheteurs à levier qui paient cher pour rester ; une cassure
  achetée à ce moment est exposée aux liquidations en chaîne (**alerte**).
- Positif ou négatif : mesure de l'humeur ; négatif, les vendeurs dominent et les cassures
  échoueraient plus souvent (**humeur**, idée inverse).

Le filtre ne crée aucun gain : il ne peut qu'éviter des trades perdants.

## Règles exactes (3 variantes, pas une de plus)

Mesure : somme des financements réglés sur les 7 jours AVANT la décision (strictement avant),
divisée par 7 = financement moyen par jour. Moins de 3 jours de données : inconnu. Perpétuel
`XUSDT`, sinon `1000XUSDT`.

- **V1, alerte** : refuser l'achat si le financement de la crypto dépasse 0,09 % par jour (trois
  fois le taux de base de Binance, environ 33 %/an). Inconnu : l'achat passe.
- **V2, humeur du marché** : n'acheter que si la moyenne BTC et ETH est positive. Inconnu : refusé.
- **V3, humeur par crypto** : n'acheter que si le financement de la crypto est positif.
  Inconnu : refusé.

Seuils fixés d'avance, aucun essai d'autres valeurs.

## Marchés et périodes

Mêmes univers, portefeuille et frais que l'étape préalable. Construction : 2020-01-01 →
2024-12-31. Données mises de côté : 2025-01-01 → 2026-11-30, ouvertes une seule fois.

## Critères (contre la règle seule, sur la même période)

En construction, une variante n'avance que si elle améliore le **gain total**, le **rapport gain /
pire baisse** et le gain avec frais doublés. S'il y en a plusieurs, une seule avance : le meilleur
rapport. S'il n'y en a aucune, la piste est rejetée **sans ouvrir** les données mises de côté.
Acceptation : les trois mêmes améliorations sur les données mises de côté. Sinon, rejet et fin des
recherches.

Contrôles : retrait au hasard du même nombre de signaux (2000 tirages), différence mensuelle
rééchantillonnée par blocs avec correction pour 3 essais, résultat par année et par phase de BTC,
test d'absence de donnée future.
