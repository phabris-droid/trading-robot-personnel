# Décisions A2 à A11 (document « Décisions_A2-A11_tradebot », 6 novembre 2026)

Toutes les recommandations sont **acceptées** par le propriétaire. Les trois qui bloquaient les
corrections C1/C2 (A2, A3, A4) ont été confirmées une seconde fois le 2026-11-09.

| # | Décision acceptée | Où dans le code | Test |
|---|---|---|---|
| A2 | 1 % de risque calculé sur le capital de **la plateforme** qui passe l'ordre ; les devises ne sont jamais additionnées pour le risque | `engine.py` `_size` (`self.equity[platform]`), `risk/sizing.py` | `test_engine_integration.py::test_decision_a2_…`, `test_risk.py` |
| A3 | Perte du jour 3 % et baisse (D1 : 10 %, D2 : pause) **par plateforme** | `risk/breakers.py` (état `breakers:<plateforme>`), `engine.py` `_safety_close` | `test_engine_integration.py::test_decision_a3_…`, `test_breakers.py` |
| A4 | L'or compte dans les **2 positions forex** et dans la **fermeture du week-end** (vendredi 20 h – dimanche 22 h 15 UTC) | `risk/breakers.py` `FOREX_PLATFORMS`, `analysts/risk_analyst.py` | `test_engine_integration.py::test_decision_a4_…`, `test_analysts.py` |
| A5 | Groupes liés : crypto (BTC, ETH, SOL) et dollar (EURUSD, GBPUSD, GOLD), 2 positions au plus par groupe | `config.yaml` `correlation_groups` | `test_analysts.py` |
| A6 | Tendance de fond en 4 h, recalculée depuis les bougies 1 h | `analysts/financial.py` | `test_analysts.py` |
| A7 | Sortie anticipée en vente du retour à la moyenne : RSI < 45 ou retour sous la moyenne | `strategies/mean_reversion.py` | `test_strategies_no_lookahead.py` |
| A8 | 10 trades par jour = ouvertures, jour UTC | `risk/breakers.py`, `journal.count_opened_since` | `test_breakers.py` |
| A9 | Calendrier : flux JSON public hebdomadaire, 2 Mo / 20 s, en cache | `analysts/news_watch.py` | `test_analysts.py` |
| A10 | Compte Capital.com hors USD : alerte, marchés Capital.com en pause en mode réel | `engine.py` `_check_account_currency` | `test_engine_integration.py::test_capital_account_not_in_usd_…` |
| A11 | Risque ouvert > 5 % = somme (distance au stop × taille) / capital de la plateforme | `analysts/risk_analyst.py` | `test_analysts.py` |
| D1 | Arrêt de sécurité à **10 %** de baisse depuis le plus haut (au lieu de 15 %), toujours par plateforme (A3) — décision du 23 nov. | `config/config.yaml` `risk.max_drawdown_pct` | `test_config.py::test_owner_decision_safety_stop_at_10_pct_drawdown`, `test_breakers.py::test_drawdown_triggers_…` |
| D2 | Règles 1 (−10 %), 2 (3 jours de baisse), 3 (+10 %) et plancher (−20 %) : pause des entrées avec origine, **jamais de fermeture ni d'arrêt d'urgence automatique** ; remplace l'arrêt de sécurité — 30 nov. | `risk/rules.py`, `risk/breakers.py`, `engine.py`, `analysts/event_report.py` | `test_pause_rules.py`, `test_rules.py`, `test_breakers.py` |

---

# Constat du 21 décembre 2026 : ce qui tourne sur le VPS

Relevé en lecture seule (commandes lancées par le propriétaire), comparé au dépôt.

| Point | Constat |
|---|---|
| Image | `ghcr.io/phabris-droid/trading-robot-personnel`, empreinte commençant par `sha256:22ee3c4d7f68`, construite le 14 déc. à 22:05 UTC |
| Code | `prod` `817de08` « Mise en ligne de dev (98a255e) », contenu identique à `dev` `98a255e` (21:56 UTC) |
| Déploiement | `/opt/tradebot/.deployed_image` porte la même empreinte (écrit par `deploy_remote.sh` après un `/health` réussi) |
| `config.yaml` chargée | SHA256 `2ee981e5…d351e`, identique à `dev` `98a255e` ; `docker diff` vide |
| Horloge | NTP actif et synchronisé (écart d'environ 0,1 ms), conteneur et hôte à la même heure UTC |
| Conteneur | en marche, sain ; redémarré le 18 déc. par un redémarrage du VPS (nouveau noyau) |

**Passé par la CI ?** Très probablement, d'après les indices ci-dessus. La preuve formelle reste à faire :
attestation de provenance de cette empreinte (page `/attestations` du dépôt GitHub).

**Non vérifié** : le mode chargé (réel d'après la vérification du 20 déc., commande à rejouer).

**Écarts avec le code testé** : en ligne, pas de `require_admissible` (le garde-fou n'existe pas dans
cette version), pas de correction du retrait Earn, pas des plafonds de risque V3 ni de la suspension
par marché. Hors image, géré à la main : `.env` (dont le mode réel), nginx, accès SSH.

**Sécurité du serveur (à décider)** : des essais de mots de passe visent le compte `deploy` (17, 18 et
20 déc.) ; le serveur les accepte encore. Les désactiver demande l'accord du propriétaire (VPS partagé).

## Décisions du propriétaire (21 déc.), appliquées sur `revue-quant-2026-12`, non mises en ligne
- `engine.require_admissible: true` (CDC V3 §4) ; `owner_validation` reste `true`.
- Mouvements de capital (dépôt, retrait, Earn) : ni gain ni perte. Sans position ni trade depuis la
  lecture précédente, un écart d'au moins 0,50 $ et 2 % multiplie les références des disjoncteurs par
  le même rapport : la baisse en pourcentage ne change pas. Une première version retirait le montant
  transféré, ce qui transformait une baisse de 10 % en 50 % : remplacée avant toute mise en ligne.
- Non couvert : un mouvement pendant une position ouverte ou un ordre incertain est encore compté comme
  une perte (2 tests `xfail`). Il faudra lire l'historique des mouvements chez la plateforme.
- Limite : des fonds retirés par un tiers seraient lus comme un retrait (alerte envoyée).

## Avant la prochaine mise en ligne
1. PR `revue-quant-2026-12` vers `dev`, CI verte, puis `dev` vers `prod` (README) ; aucun push sans accord.
2. Sur GitHub : protéger `prod`, approbation manuelle sur l'environnement `production`.
3. Après déploiement : ▶ Reprendre une fois (plancher déjà déclenché), puis revérifier empreinte,
   `config.yaml` et mode.

## Telegram : deux programmes sur le même bot (21 déc., à la suite de l'erreur du 18)
- Le robot **alerte** et ne refuse jamais de démarrer : 3 « Conflict » en 5 minutes, une alerte par
  heure au plus (Telegram, journal, tableau de bord). Une erreur isolée est seulement notée.
- Un bot par programme : le jeton du serveur ne doit pas être dans le `.env` d'un PC.
- À faire par le propriétaire : `/revoke` dans BotFather (le jeton a été visible sur une capture).

## DÉCISION DU PROPRIÉTAIRE (22 déc., après l'étape 4) : le robot ouvre en réel
Demande explicite : « mon robot doit ouvrir des positions en réel ». Risque expliqué avant : les 6 règles
perdent sur 5 ans (PF 0,71 à 0,98, environ −20 $ par an sur 600 $). Appliqué dans `config/config.yaml` :
- `engine.require_admissible: false` (aucune des 6 règles n'est admissible) ;
- `engine.socle_requis: false` : le fichier socle n'est plus exigé (le code du socle reste, `true` le rétablit) ;
- verrou conservé : perte totale maximale `perte_totale_max_usd: 10` $ depuis `reel_depuis: 2026-12-22`
  (trades fermés), puis plus aucune entrée ;
- conservés aussi : stops chez la plateforme, plafonds de risque, disjoncteurs, `/tout_arreter`,
  `owner_validation` (le bouton autonome du tableau de bord reste le commutateur).
Aucune stratégie modifiée. Pour re-verrouiller : `socle_requis: true` et `require_admissible: true`.

## DÉCISION DU PROPRIÉTAIRE (27 déc.) : le robot remet l'argent d'Earn sur le Spot
Constat du 26/12 : 48,44 $ en Earn et 0 $ sur le Spot ; le robot lisait 0 $ de capital et refusait chaque
signal. Demande : « mon robot doit pouvoir trader seul, quelque soit l'argent que j'ai sur mon spot »,
puis « construit ça ». Jusque-là, le connecteur ne savait que lire et trader (aucun déplacement d'argent).
Ajouté, et seulement ceci :
- `BinanceSpot.earn_flexible()` (lecture) et `redeem_flexible_to_spot()` (rachat Earn flexible -> SPOT).
  Garde-fous dans le connecteur : devise de cotation seulement (USDT/USDC), montant > 0 et <= plafond,
  destination `SPOT` figée dans le code, rachat partiel (jamais `redeemAll`), identifiant de produit
  alphanumérique, ordre jamais renvoyé (règle 2). Aucun retrait ni transfert hors du compte
  (test `test_the_connector_has_no_withdrawal_or_outside_transfer_code`).
- Moteur (`_repatriate_earn`, étape après la lecture du capital) : réel seulement, robot actif et
  autonome, rien d'arrêté, aucune position ouverte sur Binance, au plus un rachat par 30 min
  (mémorisé dans le journal : un redémarrage ne le répète pas), montant = min(Earn, plafond - Spot),
  jamais moins de 5 $ (minimum d'ordre Binance). Un échec envoie une alerte en clair et n'arrête rien.
- Réglages : `engine.rapatrier_earn: true`, `engine.rapatrier_earn_plafond_usd: 100`
  (`false` ou un plafond plus bas pour réduire ou couper).
- À VÉRIFIER AU PREMIER ESSAI RÉEL : la clé API doit avoir la permission « Enable Spot & Margin Trading »
  (le rachat est un endpoint TRADE) ; noms de paramètres et réponse du rachat lus dans la documentation
  Binance (pas confirmés en réel). Sans la permission, le robot alerte et ne fait rien d'autre.
Ne change ni stratégie, ni signal, ni stop, ni limite de perte. Ne garantit aucun gain.

## Sécurité du réel (22 déc.), branche `securite-reel-2026-12`
- Aucune nouvelle entrée en réel sans fichier socle rempli et autorisation écrite du propriétaire ;
  fichier absent, illisible ou moins strict que les critères gelés = bloqué. Le robot ne peut pas l'écrire.
- Perte totale maximale en réel : 10 $ depuis la date de début du réel, puis plus d'entrée.
- `/tout_arreter` coupe les entrées ; `/reprendre` ne lève que ce verrou manuel.
- Les positions ouvertes restent gérées : les verrous ne bloquent que les nouvelles entrées.
- Mesure des six règles en service (62 mois, 1 h) : 43,5 entrées par mois, aucune rentable (§10 du rapport).
- Aucune stratégie modifiée. Mise en ligne : `docs/DEPLOIEMENT_SECURITE_REEL.md` ; le propriétaire pose
  lui-même `docker-compose.prod.yml` et le dossier `/opt/tradebot/socle` sur le VPS.
- Essais à blanc : seul le suivi aux critères gelés compte ; les autres sont des doublons à fermer
  (décision du propriétaire en attente).

## DÉCISION DU PROPRIÉTAIRE (28 déc.) : règles de signal élargies pour que le robot prenne position
- Demande explicite du propriétaire, qui lève pour cette fois sa consigne « ne change aucun réglage de signal ».
- Quatre valeurs de `config/config.yaml`, choisies d'avance, NON optimisées sur l'historique (règle 8) :
  breakout.lookback 20 → 12 ; trend_ema.adx_min 20 → 15 ; mean_reversion.rsi_entry 30 → 35 ;
  mean_reversion.adx_max 25 → 30. Stops, objectifs, sorties, taille et verrous inchangés.
- Effet mesuré (12 derniers mois, signaux bruts/mois) : BTC 23,2 → 30,5 ; ETH 2,2 → 3,7 ; SOL 4,9 → 19,2.
- Aucune mesure de rentabilité de ces nouvelles valeurs : les six règles d'origine perdaient déjà sur 5 ans
  (≈ −20 $/an sur 600 $) ; plus de signaux = plus de frais. Perte totale plafonnée à 10 $ (inchangée).
- Les réglages sont partagés avec les marchés Capital.com (non alimentés).