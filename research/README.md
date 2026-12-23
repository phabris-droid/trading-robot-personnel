# research/ : recherche sur la rentabilité du robot

Objectif : une réponse **honnête** à « ce robot gagne-t-il de l'argent ? », avec des calculs qu'on peut
rejouer, des hypothèses écrites, et la trace de tous les essais, y compris les mauvais.

> Ce dossier n'est jamais importé par le robot en ligne. Il ne passe aucun ordre, ne lit aucune clé
> (hors `historique/dl5.py`, qui lit des prix avec les clés de démonstration de l'environnement) et
> n'est pas copié dans l'image Docker (`Dockerfile` ne copie que `src/`, `config/`, `scripts/`).

## Règles
1. **Tout essai est enregistré** dans `registre_essais_recherche.jsonl`, avant d'en tirer une conclusion.
   Le nombre de variantes testées sert à corriger les p-values (`stats.p_corrigee`).
2. **Les critères de réussite sont écrits avant de voir le résultat** (voir l'en-tête de chaque script).
3. **Une piste trouvée sur des données ne se confirme que sur d'autres données** (exemple : la cassure
   en 1 jour trouvée sur BTC, ETH, SOL, confirmée sur 13 autres cryptos).
4. **Un résultat mauvais est enregistré tel quel.**
5. Une hypothèse de coût moins prudente que `config/config.yaml` est interdite ; voir `COUTS.md`.

## Contenu
| Fichier | Rôle |
|---|---|
| `simulation.py` | rejeu du robot entier (vrais `Breakers`, `RiskAnalyst`, `position_size`) |
| `couts.py`, `COUTS.md` | coût d'un trade en R ; hypothèses de frais et limites |
| `stats.py` | erreur type, bootstrap, bootstrap par blocs, puissance, correction des essais multiples |
| `registre.py`, `registre_essais_recherche.jsonl` | tous les essais, 81 variantes nouvelles à ce jour |
| `manifeste.py`, `MANIFESTE_DONNEES.json` | empreinte, dates et trous de chaque fichier de prix |
| `experiments/` | les expériences (`python -m research.experiments.<nom>`) |
| `experiments/historique/` | premiers scripts, copiés tels quels, imports non garantis |
| `essai/` | essai à blanc fidèle au robot (`python -m research.essai`, page http://127.0.0.1:8769) : code du robot, stops sur bougies d'1 minute, `ecarts.csv` face au backtest. Aucun `.env`, aucune clé |
| `tests/` | `python -m pytest research/tests -q` |

## Rejouer
Depuis la racine du dépôt (les réglages sont lus dans `config/config.yaml`) :

```bash
python -m pytest research/tests -q                       # tests (secondes)
python -m research.experiments.confirmation              # cassure 1 jour, 13 cryptos (~1 min)
python -m research.experiments.puissance                 # combien de trades pour conclure (~1 min)
python -m research.experiments.diagnostic                # frais avant / après, 3 durées (longs : ~25 min la 1re fois)
python -m research.experiments.fibonacci                 # Fibonacci contre les 3 stratégies
python -m research.manifeste                             # réécrit le manifeste des données
```
Les expériences d'apprentissage (`rejeu_robot`, `preuve`, `entrainement2`, `ml3`) demandent
`pip install scikit-learn`, qui n'est **pas** une dépendance du robot.

## Données
Les prix (15 Mo de CSV) ne sont pas dans le dépôt : dossier `donnees_5_ans/` à côté de `tradebot/`, ou
variable `RESEARCH_DATA`. Binance : prix publics ; Capital.com : plateforme de démonstration.
Période : 18 nov. 2021 → 19 déc. 2026 (6 marchés) et depuis 2017 pour 13 cryptos de plus.
`MANIFESTE_DONNEES.json` permet de vérifier qu'on rejoue sur les mêmes fichiers.

## Limites à garder en tête
- 13 cryptos **encore actives aujourd'hui** : celles qui ont disparu manquent (biais du survivant).
- Marché haussier sur une grande partie de la période : un achat seul y est favorisé. Le « témoin »
  (achats sans condition, mêmes stops) sert à le mesurer.
- Simplifications de la simulation : `COUTS.md`.
- **Puissance** : pour distinguer +0,09 R par trade de zéro, il faut environ 1 400 trades, soit 14 ans de
  données au rythme des 13 cryptos et plus de 50 ans avec BTC, ETH et SOL seuls
  (`python -m research.experiments.puissance`). Un essai à blanc de quelques mois ne peut donc pas conclure.
