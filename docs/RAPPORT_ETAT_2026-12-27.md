# Rapport du 27 décembre 2026 — le robot prend-il position, trade-t-il seul, gagne-t-il ?

Écrit pour le propriétaire du robot, sans jargon. Rédigé par Claude à partir des mesures déjà faites
et de l'état du déploiement. **Claude n'a aucun accès au serveur** : tout ce qui concerne ce qui
s'est passé sur le VPS depuis le déploiement du 27/12 à midi UTC est à vérifier avec les commandes
de la section 6.

## 1. Réponses courtes

| Question | Réponse |
|---|---|
| Le robot a-t-il déjà pris une position en réel ? | **Non.** Dernière lecture (26/12) : 0 position, 0 trade fermé, 0 $ de gain, 0 $ de frais. |
| Pourquoi pas ? | Il lisait 0 $ de capital : les 48,44 $ étaient en Earn et non sur le Spot, donc **chaque signal a été refusé** (« capital non confirmé »). Aucun bug de stratégie n'est en cause. |
| Peut-il trader seul ? | **Oui, sous conditions** (section 3). Simulation : 10 positions ouvertes et refermées seules sur 90 jours. |
| A-t-il tradé seul depuis la mise en ligne du 27/12 ? | **Je ne sais pas.** Le déploiement a réussi à 11:59 UTC ; je ne vois pas le serveur. |
| Gagne-t-il de l'argent ? | **Non démontré, et les mesures disent plutôt non** : les six règles perdent sur 5 ans. |

## 2. Ce qui a changé aujourd'hui (en ligne depuis 11:59 UTC)

- **Rapatriement Earn → Spot** : le robot remet lui-même l'argent d'Earn flexible sur le Spot, jusqu'à
  100 $, au plus une fois par 30 min, sans retrait possible. **Non confirmé en réel** : la clé API doit
  avoir la permission « Spot & Margin Trading ».
- **Alerte Telegram « aucun trade depuis 2 jours »**, avec les raisons.
- **Telegram** : commande `/pourquoi` (« pourquoi le robot ne trade pas » + bilan). Ce bloc n'est plus affiché sur le tableau de bord (demande du 27/12).
- **Alertes de capital** de nouveau visibles à chaque panne (elles étaient masquées après la première).
- Aucune stratégie, aucun signal, aucun stop, aucune limite de perte modifiés.

## 3. Conditions pour qu'il prenne position tout seul

Toutes doivent être vraies en même temps :

1. **De l'USDT sur le Spot de Binance** (minimum d'un ordre : 5 $ ; en pratique la taille d'une position
   avec 48 $ est d'environ 12 $ au plus, plafond de 25 %). Sans cela : aucune position, jamais.
2. **Mode autonome activé** sur le tableau de bord (c'était le cas le 26/12).
3. **Robot « actif »**, pas en pause, pas arrêté par `/tout_arreter`.
4. **Un signal** sur une bougie d'1 heure clôturée. Fréquence mesurée sur 5 ans : environ **44 entrées
   par mois** sur les six marchés ; la crypto seule (BTC, ETH, SOL) en donne environ 17.
5. **Aucun verrou** : perte cumulée sous 10 $, plancher, disjoncteurs, annonces majeures, événement
   géopolitique, règle des « 3 clôtures journalières en baisse », plafond de 10 trades par jour.

## 4. Preuves que le robot sait trader seul

Simulation du 24/12 : 90 jours de vraies bougies d'1 heure (BTC, ETH, SOL jusqu'au 18/12), vrai moteur,
vraie configuration, mode autonome activé.

| Scénario | Signaux | Positions ouvertes | Résultat |
|---|---|---|---|
| A : 48,42 $ d'USDT sur le Spot | 57 | **10** (8 BTC, 1 ETH, 1 SOL), toutes refermées seules | −0,10 $ net, 0,24 $ de frais |
| B : 0 $ sur le Spot (la situation réelle du 26/12) | 57 | **0** | tous refusés « capital non confirmé » |

Le scénario B reproduit exactement ce qui s'est passé en vrai. Limite : simulation approximative
(les stops sont estimés avec le plus haut et le plus bas de chaque bougie), pas un essai réel.

## 5. Gagne-t-il de l'argent ? Réponse franche

Mesure sur 62 mois de vraies bougies d'1 heure, règles exactes du robot, frais et écart acheteur/vendeur
inclus, 100 $ simulés par marché :

| Marché | Entrées / mois | Facteur de profit | Résultat 5 ans |
|---|---|---|---|
| BTCUSDT | 12,2 | 0,71 | −38,9 $ |
| ETHUSDT | 2,3 | 0,89 | −4,6 $ |
| SOLUSDT | 2,7 | 0,74 | −13,0 $ |
| EURUSD | 4,9 | 0,82 | −26,7 $ |
| GBPUSD | 3,0 | 0,93 | −7,7 $ |
| GOLD | 18,5 | 0,98 | −9,7 $ |
| **Total** | **43,5** | | **−100,6 $ (≈ −20 $ par an sur 600 $)** |

Un facteur de profit au-dessus de 1 veut dire que la règle gagne ; **les six sont en dessous**. C'est
un passé simulé, pas une prédiction, et votre compte réel (48 $) est plus petit : la perte serait plus
petite, mais dans le même sens. Seuls 400 trades réels, après frais, pourraient prouver un gain
(`docs/CRITERES_ESSAI_A_BLANC.md`). Plus de trades veut dire plus de frais, pas plus de gain.

**Le robot est donc capable de prendre position et de trader seul, mais rien ne montre qu'il gagne.**
Votre perte maximale en réel est plafonnée à 10 $ (verrou `perte_totale_max_usd`), après quoi il
n'ouvre plus rien.

## 6. Comment vérifier vous-même ce qui s'est passé depuis midi (lecture seule)

À lancer sur le VPS, une commande à la fois. Aucune ne passe d'ordre ni ne lit `.env`.

```bash
# 1. Le rapatriement Earn a-t-il fonctionné ?
docker logs --since 6h tradebot 2>&1 | grep -i -E "earn|rapatri"

# 2. Positions et trades
docker exec tradebot python -c "import sqlite3; c=sqlite3.connect('file:/app/data/tradebot_live.db?mode=ro',uri=True); print('positions ouvertes :', c.execute('select count(*) from positions where closed_ts is null').fetchone()[0]); print('positions au total :', c.execute('select count(*) from positions').fetchone()[0]); print('trades fermes, gain net, frais :', c.execute('select count(*), coalesce(sum(pnl),0), coalesce(sum(fees),0) from trades').fetchone())"

# 3. Les 5 derniers refus et leur raison
docker exec tradebot python -c "import sqlite3; c=sqlite3.connect('file:/app/data/tradebot_live.db?mode=ro',uri=True); [print(r) for r in c.execute('select market, reason, created_ts from decisions where blocked=1 order by created_ts desc limit 5')]"
```

Lecture des résultats :
- Ligne « remis d'Earn flexible sur le Spot » : le rapatriement marche, le robot a du capital.
- Ligne « rapatriement Earn → Spot impossible » : permission de la clé API à vérifier.
- Rien sur Earn et 0 $ sur le Spot : le robot n'a pas pu agir (pas autonome, en pause, ou position ouverte).
- Refus « capital non confirmé » : l'argent n'est toujours pas sur le Spot.

## 7. Actions qui vous reviennent

1. Désactiver la souscription automatique Earn dans Binance (sinon l'argent y retourne).
2. Vérifier la permission « Spot & Margin Trading » de la clé API ; ne jamais cocher les retraits.
3. Lancer les trois commandes de la section 6 et me coller les résultats.
4. Décider si je publie la correction de la surveillance externe (le workflow en ligne interroge
   `/health`, caché d'Internet : il donnerait de fausses alertes ; ne pas créer `SURVEILLANCE_URL`
   avant cette correction).
5. Garder en tête : les stops sont posés chez la plateforme, et la perte totale est plafonnée à 10 $.
