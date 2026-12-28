"""Robot seul contre robot + modèle filtrant ses signaux (4 années de test, 100 $ par plateforme
et par année). Reproduit les chiffres du 19 déc. 2026. Demande scikit-learn (pip install scikit-learn).

    python -m research.experiments.rejeu_robot
"""
from __future__ import annotations

from collections import Counter

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from tradebot.settings import load_settings

from research.simulation import NAMES, YEAR, signaux, simuler

def main():
    s = load_settings(env={})
    combos = [(i, n) for i in range(len(s.markets)) for n in NAMES]
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(10) as ex:
        results = list(ex.map(signaux, combos))
    tous = [g for out, _ in results for g in out]
    end = max(e for _, e in results)
    robot = sorted([g for g in tous if any(m.symbol == g["market"] and m.strategy == g["strategy"]
                                           for m in s.markets)], key=lambda g: (g["ts"], g["market"]))
    print(f"signaux : {len(robot)} du robot, {len(tous)} au total (apprentissage)", flush=True)
    for nom, filtre in (("ROBOT SEUL", False), ("ROBOT + MODELE", True)):
        total = {"binance": [], "capital": []}
        par_marche, tous_refus, tous_clos = Counter(), Counter(), []
        print(f"\n=== {nom} ===")
        for k in range(4, 0, -1):
            debut, fin = end - k * YEAR, end - (k - 1) * YEAR
            signals = robot
            if filtre:
                train = [g for g in tous if g["exit_ts"] < debut]
                model = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                                      min_samples_leaf=100, random_state=1)
                model.fit(np.array([g["x"] for g in train]),
                          np.clip([g["r"] for g in train], -2, 3))
                an = [g for g in robot if debut <= g["ts"] < fin]
                avis = model.predict(np.array([g["x"] for g in an]))
                signals = [g for g, p in zip(an, avis) if p > 0]
                print(f"  modèle : apprend sur {len(train)} signaux, garde {len(signals)}/{len(an)}")
            equity, clos, refus = simuler(signals, debut, fin, s)
            for p in total:
                total[p].append(equity[p] - 100)
            tous_refus += refus
            tous_clos += clos
            for t in clos:
                par_marche[t["market"]] += t["pnl"]
            print(f"  année -{k} : {len(clos)} trades ; Binance 100 $ -> {equity['binance']:.1f} $ ; "
                  f"Capital 100 $ -> {equity['capital']:.1f} $", flush=True)
        r = np.array([t["r"] for t in tous_clos])
        print(f"  total : {len(r)} trades, réussite {100 * (r > 0).mean():.0f} %, "
              f"espérance {r.mean():+.3f} R ; moyenne par an Binance {np.mean(total['binance']):+.1f} $, "
              f"Capital {np.mean(total['capital']):+.1f} $")
        print("  par marché ($ sur 4 ans) :", {m: round(v, 1) for m, v in par_marche.items()})
        print("  refus et protections :", dict(tous_refus.most_common(14)))


if __name__ == "__main__":
    main()
