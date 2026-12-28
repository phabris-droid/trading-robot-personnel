"""La preuve, si elle existe : 5 critères fixés AVANT, sur le robot avec modèle (4 années jamais
vues par le modèle)."""
from concurrent.futures import ProcessPoolExecutor

from research import simulation as rc
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from tradebot.settings import load_settings

from research.couts import doubler


def main():
    s = load_settings(env={})
    combos = [(i, n) for i in range(len(s.markets)) for n in rc.NAMES]
    with ProcessPoolExecutor(10) as ex:
        results = list(ex.map(rc.signaux, combos))
    tous = [g for out, _ in results for g in out]
    end = max(e for _, e in results)
    robot = sorted([g for g in tous if any(m.symbol == g["market"] and m.strategy == g["strategy"]
                                           for m in s.markets)], key=lambda g: (g["ts"], g["market"]))
    annees = []
    for k in range(4, 0, -1):
        debut, fin = end - k * rc.YEAR, end - (k - 1) * rc.YEAR
        train = [g for g in tous if g["exit_ts"] < debut]
        model = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                              min_samples_leaf=100, random_state=1)
        model.fit(np.array([g["x"] for g in train]), np.clip([g["r"] for g in train], -2, 3))
        an = [g for g in robot if debut <= g["ts"] < fin]
        avis = model.predict(np.array([g["x"] for g in an]))
        annees.append((debut, fin, [g for g, p in zip(an, avis) if p > 0]))

    def jouer(nom, transforme):
        clos, gains = [], []
        for debut, fin, signals in annees:
            equity, c, _ = rc.simuler(transforme(signals), debut, fin, s)
            clos += c
            gains.append((equity["binance"] - 100, equity["capital"] - 100))
        r = np.array([t["r"] for t in clos])
        nul = np.random.default_rng(1).choice(r - r.mean(), (50_000, len(r))).mean(axis=1)
        print(f"{nom}: {len(r)} trades, R moyen {r.mean():+.3f}, chance {(nul >= r.mean()).mean():.3f}, "
              f"total $ {sum(a + b for a, b in gains):+.1f}, Binance {sum(a for a, _ in gains):+.1f}, "
              f"par année (Binance+Capital) {[round(a + b, 1) for a, b in gains]}", flush=True)

    jouer("NORMAL", lambda x: x)
    jouer("FRAIS DOUBLES", lambda x: [doubler(g, s) for g in x])
    jouer("SANS L'OR", lambda x: [g for g in x if g["market"] != "GOLD"])


if __name__ == "__main__":
    main()
