# tradebot — Robot de trading crypto & forex (V2, V3 en cours)

Robot qui trade 24 h/24 la crypto sur **Binance spot** et le forex/or sur **Capital.com (CFD)**,
en bougies de 1 h, depuis le VPS LWS (213.156.135.38). Démarrage en **démo**, passage en **réel**
avec 100 $ par plateforme quand `/pret` affiche PRÊT (cahier des charges, section 10).

> Le robot ne garantit aucun gain. Les CFD sont des produits à effet de levier ;
> la majorité des comptes particuliers y perdent de l'argent.

## État au 22 décembre 2026 (sécurité du réel, à lire en premier)

**Décision du propriétaire (22/12) : le robot ouvre en réel sans socle ni admissibilité** (`socle_requis: false`,
`require_admissible: false`), avec une perte totale limitée à 10 $ (`docs/DECISIONS.md`). Les six règles perdent
sur 5 ans : risque accepté.

**Code de sécurité** : le réel peut être verrouillé par un « socle » (`/opt/tradebot/socle/socle_reel.yaml`, lecture seule
pour le robot), plus une limite de perte totale (10 $), `/tout_arreter`, et un état des verrous dans
`/statut`, le tableau de bord et `/health`. Les six règles sont refusées en réel par tous les chemins
d'entrée (preuve : `docs/RAPPORT_PROJET_2026-12-22.md` §10). Procédure de mise en ligne et contrôles :
`docs/DEPLOIEMENT_SECURITE_REEL.md`. 718 tests, ruff et mypy propres.

**Mesure du 22 déc. (62 mois, règles 1 h réelles)** : environ 43 entrées par mois sur les six marchés,
facteur de profit 0,71 à 0,98, aucune règle rentable (−100 $ sur six comptes de 100 $ en 5 ans). Le
robot ne gagne pas d'argent avec ces règles ; le verrou le protège, il ne le rend pas gagnant.

---

## État au 21 décembre 2026

**En ligne** (mode réel, autonome, mais **en pause**, aucun trade depuis le début) : le robot voit un
capital Binance de 0 $ parce que l'argent est dans Earn, donc la règle « plancher » bloque toutes
les entrées. La clé Binance est en lecture seule et le compte Capital.com est à 0 $.

**Rien n'est prouvé sur sa rentabilité.** Rejoué sur 5 ans (nov. 2021 – déc. 2026, mêmes frais
que le réel), le robot ne gagne pas : aucune des 3 stratégies n'est rentable sur ses 6 marchés
en bougies d'1 h, après frais. Les frais dépassent le gain avant frais (15 à 23 % du risque par
trade sur Binance en 1 h, 3 à 4 % en 1 jour). Essayés sans succès : bougies de 4 h et d'1 jour,
modèle d'apprentissage filtrant les signaux (3 versions, 7 méthodes), stratégie de Fibonacci.
Seule piste restante, non prouvée : la cassure en bougies d'**1 jour** sur crypto (+9 % du risque
par trade sur 13 cryptos non utilisées pour la trouver, mais 31 chances sur 100 que ce soit du
hasard). Verdict complet : **non démontré** (`research/RAPPORT_FINAL.md`). L'essai à blanc ci-dessous
vérifie la mécanique, il ne peut pas prouver la rentabilité.

**Ce qui tourne** (constat du 21 déc., `docs/DECISIONS.md`) : la branche `prod`, soit `dev` `98a255e`
du 14 déc. Sans garde-fou de rentabilité, et un virement vers Earn y compte comme une perte.

**Prêt sur la branche `revue-quant-2026-12`, ni poussé ni mis en ligne** (675 tests locaux, ruff et
mypy propres ; la CI n'a jamais tourné dessus) : garde-fou de rentabilité actif
(`require_admissible: true`), virement vers Earn sans position qui ne déclenche plus le plancher,
perte maximale par semaine de 6 %, plafonds de risque (groupe crypto 2 %, devise nette 2 %), taille
réduite en baisse du capital, suspension automatique d'une stratégie **marché par marché**,
statistiques par trade (R, MAE, MFE, glissement), pipeline de validation V3 en 7 étapes,
commandes Telegram `/strategies /risque /conseillers /suspendre /reactiver`, titres d'actualité
mesurés sans bloquer (`headlines_shadow`), conseiller IA en observation seulement.

**Essai à blanc** (argent fictif, aucun ordre, hors dépôt, dossier `essai_a_blanc/` à côté de
`tradebot/`) : `tout_seconde.py` suit les 6 marchés, la cassure en 1 jour (deux versions) et ETH
avec modèle, chaque seconde, page <http://127.0.0.1:8766>. Une surveillance Windows le relance s'il
s'arrête et écrit un bilan chaque matin à 8 h dans `essai_a_blanc/bilans/dernier_bilan.md`.
Une version serveur prête (Docker, séparée du robot) est dans `essai_a_blanc/vps/` ; elle n'est pas
installée. Conclure demande au moins 30 trades fermés, donc plusieurs mois.

Les mesures sur 5 ans sont rejouables avec les scripts de `research/` (méthode, hypothèses de coûts,
registre de tous les essais, tests : voir `research/README.md`). Les données de prix, elles, sont dans
`donnees_5_ans/`, hors dépôt ; `research/MANIFESTE_DONNEES.json` en donne l'empreinte.

## Arborescence

```
tradebot/
├── config/config.yaml          # marchés, stratégies, risque, analystes (seul endroit à modifier)
├── src/tradebot/
│   ├── __main__.py             # point d'entrée : python -m tradebot
│   ├── settings.py             # chargement + validation stricte de config.yaml et .env
│   ├── engine.py               # boucle principale (cycle, bougie clôturée, arrêt propre SIGTERM)
│   ├── journal.py              # SQLite : tradebot_demo.db / tradebot_live.db
│   ├── pipeline.py             # validation V3 en 7 étapes (walk-forward, Monte Carlo, registre d'essais)
│   ├── performance.py          # R par trade, baisse maximale, suspension d'une stratégie
│   ├── scheduler.py            # rapport 7 h UTC, audit dimanche 18 h UTC, chien de garde
│   ├── brokers/                # Binance (HMAC) et Capital.com (CST + X-SECURITY-TOKEN)
│   ├── strategies/             # trend_ema, mean_reversion, breakout + indicateurs
│   ├── risk/                   # taille de position, disjoncteurs
│   ├── analysts/               # veille marché, analyste financier, risques, IA Claude, superviseur
│   ├── execution/              # ordres, stops côté plateforme, ordres incertains, réconciliation
│   └── interfaces/             # tableau de bord web, Telegram, rapports
├── scripts/validate_markets.py # validation historique 12 mois (PF ≥ 1,1, ≥ 20 trades)
├── scripts/backtest.py
├── deploy/                     # harden_vps.sh, audit_vps.sh, install_systemd.sh, Caddyfile
├── research/                   # recherche de rentabilité, jamais importée par le robot (voir son README)
├── tests/                      # pytest (réseau simulé, aucun vrai compte)
├── data/                       # bases SQLite, audits/, sauvegardes (seul dossier inscriptible)
├── Dockerfile
└── docker-compose.yml
```

## Lancer le projet avec Docker (aucune installation Python requise)

Seul prérequis : [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows / macOS)
ou Docker Engine + plugin compose (Linux).

```bash
git clone -b dev https://github.com/phabris-droid/trading-robot-personnel.git
cd trading-robot-personnel
docker compose up -d --build
```

- Tableau de bord / santé : <http://127.0.0.1:8080/health>
- Journaux : `docker compose logs -f`
- Arrêt : `docker compose down` (les données restent dans le volume `tradebot-data`)
- Après une modification du code ou de `config/config.yaml` : `docker compose up -d --build`
- Validation historique (avant la démo, CDC §3) : **dans le conteneur**, pour que le robot voie le
  résultat dans son volume de données (`/pret`) : `docker compose exec tradebot python scripts/validate_markets.py`
  (sur le VPS : `docker compose -f docker-compose.prod.yml exec tradebot python scripts/validate_markets.py`)

Sans fichier `.env`, le robot démarre en **démo, sans clés** (aucun ordre possible).
Pour brancher les comptes démo : `cp .env.example .env`, remplir les clés, relancer.

Lancer les tests sans rien installer :

```bash
docker run --rm -v "$PWD":/app -w /app python:3.12-slim \
  sh -c 'pip install -q -e ".[dev]" && python -m pytest -q'
```

## Développement local (facultatif, sans Docker)

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python scripts/validate_markets.py          # hors Docker : écrit ./data/validation.json
```

Voir `STACK.md` pour les choix techniques.

## Branches et pipelines

```
dev (travail, tests, démo) ──mise en ligne──▶ prod ──▶ CI ──▶ image testée ──▶ VPS ──▶ /health
                                                                              └─ échec : retour à
                                                                                 l'image précédente
```

| Branche | Rôle | Pipeline |
|---------|------|----------|
| `main`  | vide, non utilisée | aucun |
| `dev`   | travail et tests | `CI` (ci-dessous), à chaque push |
| `prod`  | ce qui est en ligne (depuis le 14 déc. 2026 : `dev` `98a255e`) | `CD prod` : CI → image construite une fois, démarrée et analysée → publiée par empreinte → VPS → `/health`, retour arrière automatique si KO |

### Ce que vérifie la CI (5 étapes, tout est bloquant)

| Étape | Points |
|---|---|
| **1 · Analyse statique** | hygiène du dépôt (`.env`, bases, gros fichiers, `.env.example`) · secrets (**gitleaks**, tout l'historique) · workflows (**actionlint**) · scripts shell (`bash -n`, **shellcheck**) · lint (**ruff**) · typage (**mypy**) · sécurité du code (**règles bandit**) · configuration du robot (`config.yaml` valide, mode réel refusé sans confirmation) · cohérence des **versions exactes** · dépendances vulnérables (**pip-audit**) |
| **2 · Tests** | 6 domaines en parallèle : stratégies & risque, plateformes & exécution, journal & configuration, moteur (intégration, pannes), interface & sécurité, **propriétés (hypothesis)** · **tests isolés** : suite complète sans aucun accès réseau et dans un ordre aléatoire · couverture combinée **≥ 85 %** et contrôle qu'aucun test n'est oublié |
| **3 · Conteneur** | build (une image partagée) · démarrage sans `.env` (`/health` = moteur vivant) · **arrêt propre sur SIGTERM** · **durcissement vérifié** (uid 10001, lecture seule, capacités retirées, 1 Go, port 127.0.0.1) · **faux secrets jamais journalisés** + contrôle d'accès du tableau de bord · **Trivy** + inventaire **SBOM** |
| **4 · Préparation à la production** | compose de production (`.env` obligatoire, journaux limités) et **mode réel refusé dans le conteneur** · **redémarrage** avec données conservées · **répétition du déploiement** avec une image cassée → **retour automatique** à la version précédente |
| **5 · Verdict** | tableau récapitulatif de tous les points |

En plus : workflow **Sécurité** (CodeQL sur le Python et les workflows, revue des dépendances
des pull requests, passage chaque lundi) et, à la mise en ligne, **attestation de provenance
signée** de l'image publiée.

Le nombre de tests et la couverture sont affichés dans le résumé de chaque exécution.

Mettre en ligne ce qui est sur `dev` (le contenu de `prod` est remplacé par celui de `dev`,
sans push forcé) :

```bash
git checkout prod && git merge -s ours --no-commit dev && git read-tree -u --reset dev \
  && git commit -m "Mise en ligne de dev" && git push && git checkout dev
```

Si la CI échoue, rien n'est déployé.

Régénérer les versions exactes après une modification de `pyproject.toml` :

```bash
uv pip compile pyproject.toml --python-version 3.12 --python-platform x86_64-unknown-linux-gnu --no-header -o requirements.lock
uv pip compile pyproject.toml --extra dev --python-version 3.12 --python-platform x86_64-unknown-linux-gnu --no-header -o requirements-dev.lock
```

### Configuration à faire une fois
1. **GitHub → Settings → Environments → `production`** : ajouter les secrets `VPS_HOST`,
   `VPS_USER` (= `deploy`), `VPS_SSH_KEY`, `VPS_KNOWN_HOSTS`. Tant qu'ils manquent, l'image est publiée mais le déploiement est sauté.
   Conseillé : cocher *Required reviewers* pour valider chaque mise en ligne d'un clic.
2. **GitHub → Settings → General → Default branch** : choisir `dev` (puisque `main` reste vide).
3. **Sur le VPS** : installer Docker, lancer `harden_vps.sh --deploy-key deploy.pub` (clé du
   pipeline limitée à une commande forcée), poser `/opt/tradebot/.env` (`chmod 600`) et
   `/opt/tradebot/docker-compose.prod.yml`. Le pipeline n'envoie que l'empreinte de l'image.

## Erreurs connues (de la plus grave à la moins grave)

État au 2026-11-09, après l'étape 11 de `PROMPTS_CLAUDE_CODE.md` **et son contre-audit** : les
trois sous-agents (trading, sécurité, testeur adverse) ont été relancés sur le code corrigé ;
tous leurs constats critiques et majeurs sont corrigés avec un test de non-régression. CI
`dev` verte : **483 tests**, run 42650630219, 30 points sur 30.
Conformité au cahier des charges : [docs/CONFORMITE_CDC.md](docs/CONFORMITE_CDC.md) ·
analyse initiale : [docs/ETAPE_0_ANALYSE.md](docs/ETAPE_0_ANALYSE.md) ·
déploiement : [docs/DEPLOIEMENT.md](docs/DEPLOIEMENT.md).

### Encore ouvertes (aucune ne dépend du code ; décisions : [docs/DECISIONS.md](docs/DECISIONS.md))

Cahier des charges final : **[docs/CAHIER_DES_CHARGES_V3.md](docs/CAHIER_DES_CHARGES_V3.md)**.

| Point | Ce qu'il faut | Qui |
|---|---|---|
| Tests sur les vraies API (Binance, Capital.com, Claude, Telegram) | clés démo dans `.env`, puis `python scripts/check_connections.py` | propriétaire |
| Validation des marchés Capital.com (EURUSD, GBPUSD, GOLD) | clés démo Capital.com, puis `scripts/validate_markets.py` | propriétaire |
| Première mise en ligne (CD `prod`) | secrets de l'environnement `production`, `harden_vps.sh --deploy-key …` | propriétaire |
| CNN et site du Kremlin | aucune connexion sécurisée (HTTPS) : remplacés par TASS et d'autres chaînes | limite externe |
| USDT personnels comptés comme capital du robot sur Binance | sous-compte Binance dédié au robot (recommandé) | limite connue (CDC §11) |

Corrigés le 18 novembre 2026 : historique OCO complet (n7), actions Docker exercées en CI
(n8), écritures refusées bornées (n9), capital non jugé pendant un ordre incertain (M4-b),
conversion de devise Capital.com (P2), stop suiveur après 1 R (P2).

### Audit du 18 novembre 2026 (stop suiveur, veille géopolitique, sécurité) : du plus critique au moins critique

| Gravité | Erreur | Commit |
|---|---|---|
| 🔴 | Stop suiveur Binance : nouvel OCO refusé → position sans stop (désormais : ancien stop remis, sinon fermeture aussitôt) | `e08d2e9` |
| 🔴 | Veille géopolitique : une même organisation (2 flux) ou l'IA seule pouvaient « confirmer » un événement ; ancienne confirmation retenue | `e08d2e9` |
| 🟠 | Stop suiveur appliqué au retour à la moyenne (mesuré : dégrade SOL) ; moteur et backtest calculés différemment | `238ab97` |
| 🟠 | Identifiant de l'OCO reposé non journalisé (marché en pause au redémarrage) ; déploiement acceptant n'importe quelle image | `68f7208`, `21a6328` |
| 🟠 | Disjoncteurs suspendus sans limite par un ordre incertain (désormais 30 min au plus) | `e08d2e9` |
| 🟠 | Conversion de devise impossible marché fermé ; validation d'un marché effacée par une panne de données | `cce3270` |
| 🟡 | Sauvegarde pouvant copier une base SQLite en cours d'écriture | `cec19f8` |
| 🟡 | Titres externes cliquables dans Telegram (liens, commandes) | `8fca7a5` |
| 🟡 | Mots-clés trop courts / flux en double acceptés dans la configuration | `7c4247b` |
| ⚪ | Limite d'essais du tableau de bord contournable en IPv6 ; mémoire vidée d'un coup | `8811665` |
| ⚪ | Vérification des connexions refusant un compte hors USD que le robot accepte | `baf733e` |
| ⚪ | Stop logiciel : prix indisponible signalé à tort comme « fermeture impossible » | `6109883` |
| ⚪ | Audit VPS sans contrôle de la règle sudo du compte `deploy` | `b5e431d` |

Restent documentés, sans correction de code : outils de la CI installés sans empreintes
(versions figées), Dependabot ne met pas à jour les fichiers `.lock` (mise à jour manuelle avec
`uv pip compile --generate-hashes`), et une source d'actualités dont le nom DNS pointerait vers
une adresse interne n'est filtrée que par son nom (le conteneur n'a accès à aucun service
interne).

### Contre-audit (2ᵉ passage) : erreur → commit → test

| Gravité | # | Erreur | Commit | Test |
|---|---|---|---|---|
| 🔴 | T1 | Sortie partielle Binance soustraite à chaque cycle : position déclarée fermée, reste sans stop (régression C1) | `5a46c0a` | `test_binance.py::test_audit1_partial_exit_is_counted_once_…` |
| 🔴 | T2 | État moteur écrit pendant une panne du journal : arrêt d'urgence effacé (régression ADV14) | `4df7263` | `test_engine_integration.py::test_audit2_…` |
| 🔴 | T3 | Ordre « pending » après un arrêt brutal jamais recherché | `8a2771b` | `test_engine_integration.py::test_audit3_…` |
| 🔴 | R03 | OCO illisible / invisible : second OCO ou vente sur les avoirs personnels | `abbe4e5`, `fa66b99` | `test_binance.py::test_r03_…` (3 cas) |
| 🔴 | R09 | Solde Capital.com nul lu comme 2,5 $ : arrêt de sécurité, tout fermé | `afacc01` | `test_capital.py::test_r09_…` |
| 🟠 | T4 / T5 | Vente de sortie incertaine oubliée au redémarrage ; OCO reposé avant de la chercher | `3a1e4d8` | `test_binance.py::test_audit4_…`, `::test_audit5_…` |
| 🟠 | T6 | Position « incohérente » sans stop logiciel | `4540d22` | `test_engine_integration.py::test_audit6_…` |
| 🟠 | T7 | OCO incertain suivi d'une vente au marché | `99c671a` | `test_binance.py::test_audit7_…` |
| 🟠 | T8 | Entrées sur un capital non confirmé (disjoncteurs non mesurés) | `9df2998`, `dcc8498` | `test_engine_integration.py::test_audit8_…` |
| 🟠 | R04 / R05 / T9 | Quantité ou cotation nulle : exception imprévue, achat sans stop | `021440b`, `e1ca5a7` | `test_binance.py::test_r04_…`, `::test_audit9_and_r05_…` |
| 🟠 | R06 / T13 | Poussière de frais ou gains USDT pris pour un avoir inexpliqué : Binance en pause | `75a2cc7`, `867fa9f` | `test_binance.py::test_r06_…`, `::test_audit13_…` |
| 🟠 | R08 / R10 | Horloge du VPS décalée : signal périmé tradé, bougie en cours utilisée | `45dc7eb` | `test_engine_integration.py::test_r08_…`, `test_capital.py::test_r10_…` |
| 🟠 | R11 | Avalanche d'alertes « journal indisponible » (Telegram saturé) | `c68747e` | `test_engine_integration.py::test_r11_…` |
| 🟠 | R12–R15 | États enregistrés mal typés : démarrage ou disjoncteurs cassés | `4df7263`, `8c643af` | `::test_audit12_…`, `::test_r13_…`, `test_breakers.py::test_r15_…` |
| 🟠 | S1 | Anti-force-brute inopérant (décision : limite par adresse IP) | `909b4b7`, `053abe5` | `test_dashboard.py::test_failed_attempts_are_limited_per_address_…` |
| 🟠 | S2 | `feedparser` pouvait ouvrir un fichier local (`/dev/zero`) | `a556006` | `test_analysts.py::test_feed_body_is_never_opened_…` |
| 🟠 | S3 / S4 | Trivy avec le socket Docker ; actions et images par étiquette mobile | `4e0aed8`, `ea609d2` | `test_deploy.py::test_tool_and_base_images_…`, `::test_every_github_action_…` |
| 🟠 | S5 | Clé de déploiement équivalente à root (décision : commande forcée) | `27dfc8b` | `test_deploy.py::test_deploy_key_is_limited_…` |
| 🟠 | S6 | Sauvegardes et phrase sur le même serveur (décision : clé publique + copie externe) | `6d6d12a` | `test_deploy.py::test_backups_use_the_owner_public_key_…` |
| 🟡 | S8 / S9 / S12 | Redirections vers des noms internes, corps compressé, déploiement depuis une autre branche | `e3aca46`, `4e0aed8` | `test_analysts.py::test_redirect_to_internal_looking_names_…`, `::test_compressed_body_…` |
| 🟡 | T10 / T11 / R14 / R16 | Constat de réconciliation non isolé, double absence, écriture d'état hors verrou, configurations absurdes | `9a36860`, `bf2f7a3`, `a833e21` | `test_engine_integration.py::test_audit10_…`, `test_capital.py::test_audit11_…`, `::test_r14_…`, `test_config.py` (R16) |
| 🟡 | S7 / S10 / S11 / S13 / S14 | Mot de passe court en démo, titre piégé relevant tous les impacts, dépendances sans empreintes, Caddy sans HSTS et `/health` public, SSH ouvert à tout compte | `ef485a8`, `46066a7`, `025ec0c`, `befd071`, `3cef436` | `test_dashboard.py::test_short_password_…`, `test_analysts.py::test_s10_…`, `test_deploy.py::test_every_dependency_…`, `::test_caddy_…`, `::test_ssh_is_limited_…` |
| — | A2 / A3 / A4 | Décisions bloquantes confirmées : risque par plateforme, disjoncteurs par plateforme, or = forex | `c333128` | `test_engine_integration.py::test_decision_a2_…`, `::test_decision_a3_…`, `::test_decision_a4_…` |

### 1er passage de l'étape 11 : erreur → statut → commit → test

Gravité : 🔴 critique · 🟠 majeure · 🟡 moyenne · ⚪ mineure / doublon.

| Gravité | # | Erreur | Commit | Test de non-régression |
|---|---|---|---|---|
| 🔴 | C1 | Stop-limit Binance déclenché mais non exécuté (prix sauté) : position sans protection ; exécution partielle soustraite deux fois | `2c69eb8`, `af21ece` | `test_binance.py::test_triggered_stop_limit_left_unfilled_is_cancelled_and_sold`, `::test_partially_filled_stop_is_counted_once` |
| 🔴 | C2 | Vente de sortie Binance incertaine renvoyée sans recherche (vente des avoirs personnels) | `c322691` | `test_binance.py::test_uncertain_exit_sell_is_searched_never_resent`, `::test_uncertain_exit_sell_not_found_twice_is_sent_again` |
| 🔴 | C3 / ADV7 | Confirmation Capital.com en erreur (404, 4xx, 429) après un ordre accepté classée « refusée » | `3047748` | `test_capital.py::test_adv07_unreadable_confirmation_after_accepted_order_is_uncertain` |
| 🔴 | ADV4–6 | Réponse d'achat Binance sans quantité, quantité ou commission nulle : ordre « refusé » ou exception, BTC sans stop | `5e35223` | `test_binance.py::test_adv04_…`, `::test_adv05_…`, `::test_adv06_…`, `::test_unexpected_exception_after_sending_is_uncertain` |
| 🔴 | ADV8–10 | Capital.com : confirmation sans niveau, `dealId` nul, liste des positions tronquée prise pour « aucune position » | `3047748` | `test_capital.py::test_adv08_…`, `::test_adv09_…`, `::test_adv10_…` |
| 🔴 | M3 / ADV13–15 | Journal illisible au redémarrage : arrêt de sécurité écrasé, arrêt d'urgence oublié ; état corrompu bloquant tout le cycle | `1198957`, `b6ff866` | `test_breakers.py::test_adv13_…`, `::test_adv15_…`, `test_engine_integration.py::test_adv14_…`, `::test_adv15_a_failing_step_…` |
| 🔴 | M5 / ADV12 | Krach régulier caché derrière des remises en attente successives (aucun disjoncteur) | `1198957` | `test_breakers.py::test_adv12_steady_crash_cannot_hide_behind_equity_confirmation` |
| 🔴 | ADV2 | `NaN` / `inf` acceptés dans config.yaml : disjoncteurs muets | `9f54bd2` | `test_config.py::test_bad_config_blocks_start[perte max NaN …]` |
| 🟠 | ADV1 | URL « démo » pouvant pointer vers la vraie plateforme | `9f54bd2`, `b6ff866` | `test_config.py::test_bad_config_blocks_start[URL démo …]` |
| 🟠 | M1 | Exception imprévue dans la recherche d'un ordre incertain : cycle interrompu | `5e35223` | `test_binance.py::test_unexpected_exception_after_sending_is_uncertain` |
| 🟠 | M2 | Identifiant de l'OCO reposé non journalisé | `a113b3d` | `test_engine_integration.py::test_replaced_oco_reference_is_journaled` |
| 🟠 | M4 | Capital Binance : vente comptée deux fois (USDT + position) entre l'exécution et sa constatation | `f7c918e` | `test_binance.py::test_equity_never_counts_an_already_sold_position_twice` |
| 🟠 | M6 | Taille calculée sur la clôture du signal ; signal périmé tradé | `8d3bc56` | `test_engine_integration.py::test_size_uses_current_price_…`, `::test_stale_signal_is_not_traded` |
| 🟠 | M7 | `dealReference` Capital.com perdue au redémarrage | `d9c54e0` | `test_capital.py::test_deal_reference_survives_a_restart` |
| 🟠 | M8 | Position Capital.com réapparue après fermeture ignorée en silence | `6a538dd` | `test_capital.py::test_position_reappearing_…` |
| 🟠 | M9 / m1 | Ordres incertains hors des plafonds ; arrêt d'urgence « terminé » malgré un ordre incertain | `9ce9690` | `test_engine_integration.py::test_uncertain_orders_count_in_position_limits`, `::test_emergency_is_not_finished_…` |
| 🟠 | K1 | Lecture de capital aberrante retenue et journalisée | `de893d5` | `test_engine_integration.py` (K1) |
| 🟠 | K3 | Validation et superviseur hors des conditions réelles du compte | `ce25bfe` | `test_backtest.py::test_real_conditions_…` |
| 🟠 | K5 | Conseillers appelés avant la taille, avec un risque fictif de 1 % | `f851814` | `test_engine_integration.py::test_advisors_receive_the_real_risk_…` |
| 🟠 | ADV11 | Bougie Capital.com en cours utilisée si l'horloge locale avance | `281eac5` | `test_capital.py::test_adv11_…` |
| 🟠 | S3 / S4 | Veille : redirections vers HTTP ou adresses internes, compression, calendrier figé sans effet | `8fcc8ca` | `test_analysts.py::test_redirect_to_plain_http_…`, `::test_frozen_calendar_raises_so_live_blocks` |
| 🟠 | S5 | Configuration SSH du robot lue après `50-cloud-init.conf` (mot de passe resté actif) | `05a5eb8` | `test_deploy.py::test_ssh_dropin_is_read_before_cloud_init` |
| 🟠 | S10 / S11 | Pas d'en-têtes anti-clickjacking ; formulaire d'un autre site sans Origin accepté | `115836b` | `test_dashboard.py::test_security_headers_…`, `::test_form_posts_without_origin_are_refused` |
| 🟠 | S12 | Commandes Telegram acceptées de tout membre du chat du propriétaire | `af21ece`, `43d93ce` | `test_interfaces.py::test_command_from_another_user_…` |
| 🟡 | S13 | Données envoyées à l'IA tronquées à 200 caractères (JSON illisible) | `c5f9464` | `test_analysts.py::test_decision_data_is_sent_whole_…` |
| 🟡 | K2 | Validation historique invisible pour /pret dans le conteneur | `560f749` | `test_interfaces.py` (K2) |
| 🟡 | K4 | Sauvegarde et audit absents en mode de repli systemd | `175a9c0` | `test_deploy.py::test_backup_and_audit_cover_both_…` |
| 🟡 | K6 | Rafraîchissement du tableau de bord codé en dur | `6f256a2` | `test_interfaces.py::test_refresh_delay_comes_from_config` |
| 🟡 | K7 | Journaux en `print` au lieu de structlog | `8f655f3` | `test_interfaces.py::test_logs_are_one_json_line_per_event` |
| 🟡 | K8 / m11 | Pauses par marché perdues au redémarrage | `32efaf5` | `test_engine_integration.py::test_market_pause_survives_restart_…` |
| 🟡 | A1 / A2 | Taille Capital.com non arrondie au pas ; ordre incertain non retrouvé après arrondi | `0e3ef51`, `8332b20` | `test_capital.py::test_size_is_rounded_down_…`, `::test_uncertain_order_matches_…` |
| 🟡 | A3 | Budgets IA remis à zéro à chaque redémarrage | `d58cc45` | `test_analysts.py::test_ai_budget_survives_a_restart` |
| 🟡 | A4 | État de contrôle modifié par plusieurs fils sans verrou | `1acf79f` | `test_engine_integration.py::test_control_state_is_safe_across_threads` |
| 🟡 | A5 | Backtest : stop toujours exécuté au prix exact | `edf12e7` | `test_backtest.py::test_stop_exits_include_gap_and_slippage` |
| 🟡 | A6 / m10 | P&L calculé sur la cotation, pas sur le prix exécuté | `b186e9f` | `test_engine_integration.py::test_closed_trade_uses_the_real_exit_price_…` |
| 🟡 | A7 | Capital journalisé à chaque cycle | `3eec1b8` | `test_engine_integration.py::test_equity_is_journaled_at_most_…` |
| 🟡 | A8 | Bougies relues à chaque cycle | `8a27c27` | `test_engine_integration.py::test_candles_are_not_refetched_…` |
| 🟡 | A9 | Devises d'annonces bloquant les cryptos codées en dur | `0f3b068` | `test_analysts.py::test_crypto_announcement_currencies_…` |
| 🟡 | A10 | Compte Capital.com hors USD non détecté | `b2dc889` | `test_engine_integration.py::test_capital_account_not_in_usd_…` |
| 🟡 | ADV3 | Période d'indicateur plus longue que les bougies chargées : marché muet | `9f54bd2` | `test_config.py::test_bad_config_blocks_start[EMA plus longue …]` |
| ⚪ | D1–D8 | Doublons : groupe dollar / limite forex (documenté), `FOREX_PLATFORMS`, audit hebdomadaire, statistiques, alerte par défaut, `parse_retry_after`, `min_equity` (documenté), données de test | `b2d44dc` … `723c5a8` | `test_analysts.py::test_forex_platforms_defined_once`, `test_backtest.py::test_backtest_and_reports_share_…`, `test_interfaces.py::test_engine_default_alert_…`, `test_capital.py::test_retry_after_parsing_…` |
| ⚪ | D9 | Section « Erreurs connues » périmée | ce commit | — |
| ⚪ | n3 | Scripts `deploy/` vides | étape 10 | `test_deploy.py` |
