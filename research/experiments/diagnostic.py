"""Pourquoi le robot ne gagne pas : gain AVANT frais, frais, gain APRÈS frais (en R = risque d'un
trade), puis les mêmes 3 stratégies sur des bougies de 4 h et d'1 jour, jugées avec les 5 critères
(robot SANS modèle)."""
import pickle
from concurrent.futures import ProcessPoolExecutor

from research import simulation as rc
import numpy as np
from tradebot.backtest import load_csv
from tradebot.settings import load_settings

from research.common import grouper
from research.couts import doubler

PAS = {"1 jour": 24, "4 h": 4, "1 h": 1}  # les plus rapides à calculer d'abord
CACHE = rc.DATA / "cache"


def calculer(args):
    index, name, heures = args
    garde = CACHE / f"{index}_{name}_{heures}.pkl"   # calcul repris là où il s'était arrêté
    if garde.exists():
        return pickle.loads(garde.read_bytes())      # fichier écrit par ce script
    s = load_settings(env={})
    m = s.markets[index]
    df = load_csv(rc.DATA / f"{m.platform}_{m.symbol}.csv")
    if heures > 1:
        df = grouper(df, heures * 3600)
    out, end = rc.signaux((index, name), df=df)
    nuit = s.costs.of(m.platform).financing_daily_pct / 2400
    for g in out:  # rc compte le financement d'UNE heure par bougie : on complète
        extra = g["entry"] * nuit * (g["exit_ts"] - g["ts"]) / 3600 * (1 - 1 / heures)
        g["unit"] -= extra
        g["r"] -= extra / abs(g["entry"] - g["stop"])
    garde.write_bytes(pickle.dumps((heures, out, end)))
    return heures, out, end


def main():
    s = load_settings(env={})
    CACHE.mkdir(exist_ok=True)
    pool = ProcessPoolExecutor(11)
    for nom, heures in PAS.items():
        combos = [(i, n, heures) for i in range(len(s.markets)) for n in rc.NAMES]
        results = list(pool.map(calculer, combos))
        end = max(e for _, _, e in results)
        debut4 = end - 4 * rc.YEAR
        tous = [g for _, out, _ in results for g in out if g["ts"] >= debut4]
        print(f"\n=== bougies {nom} ===", flush=True)
        for strat in rc.NAMES:
            for plat in ("binance", "capital"):
                t = [g for g in tous if g["strategy"] == strat and g["platform"] == plat]
                if not t:
                    continue
                net = np.array([g["r"] for g in t])
                frais = np.array([g["r"] - doubler(g, s)["r"] for g in t])
                print(f"  {strat:12} {plat:8} {len(t):5} signaux, réussite {100 * (net > 0).mean():3.0f} %, "
                      f"avant frais {(net + frais).mean():+.3f} R, frais {frais.mean():.3f} R, "
                      f"après frais {net.mean():+.3f} R", flush=True)

        robot = sorted([g for g in tous if any(m.symbol == g["market"] and m.strategy == g["strategy"]
                                               for m in s.markets)], key=lambda g: (g["ts"], g["market"]))

        def jouer(libelle, signaux):
            clos, gains = [], []
            for k in range(4, 0, -1):
                equity, c, _ = rc.simuler(signaux, end - k * rc.YEAR, end - (k - 1) * rc.YEAR, s)
                clos += c
                gains.append((equity["binance"] - 100, equity["capital"] - 100))
            r = np.array([t["r"] for t in clos])
            if not len(r):
                print(f"  ROBOT {libelle}: aucun trade")
                return
            nul = np.random.default_rng(1).choice(r - r.mean(), (50_000, len(r))).mean(axis=1)
            print(f"  ROBOT {libelle}: {len(r)} trades, R moyen {r.mean():+.3f}, chance "
                  f"{(nul >= r.mean()).mean():.3f}, total $ {sum(a + b for a, b in gains):+.1f}, "
                  f"Binance {sum(a for a, _ in gains):+.1f}, par année "
                  f"{[round(a + b, 1) for a, b in gains]}", flush=True)

        jouer("NORMAL", robot)
        jouer("FRAIS DOUBLES", [doubler(g, s) for g in robot])
        jouer("SANS L'OR", [g for g in robot if g["market"] != "GOLD"])


if __name__ == "__main__":
    main()
