"""Un seul essai : le même modèle, entraîné sur BEAUCOUP plus de données (13 cryptomonnaies de plus,
depuis 2017, prix publics Binance), jugé avec les mêmes 5 critères que preuve.py."""
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from research import simulation as rc
import httpx
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from tradebot.backtest import binance_history, load_csv, save_csv
from tradebot.settings import load_settings

from research.couts import doubler

PLUS = rc.DATA / "plus"
PIECES = ["BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "LTC", "LINK", "TRX", "AVAX", "DOT",
          "BCH", "XLM", "ATOM", "ETC"]


def telecharger(piece):
    chemin = PLUS / f"{piece}USDT.csv"
    if chemin.exists():
        return chemin
    url = load_settings(env={}).platforms.binance.market_data_url
    morceaux, debut, fin = [], 1_500_000_000, time.time()
    with httpx.Client(timeout=40) as http:
        while debut < fin:                              # par tranches d'un an, avec reprises
            for essai in range(5):
                try:
                    morceaux.append(binance_history(http, url, f"{piece}USDT", debut,
                                                    min(debut + 31_536_000, fin)))
                    break
                except httpx.HTTPError:
                    if essai == 4:
                        raise
                    time.sleep(5 * (essai + 1))
            debut += 31_536_000
    df = pd.concat([m for m in morceaux if len(m)]).drop_duplicates("ts").sort_values("ts")
    save_csv(df.reset_index(drop=True), chemin)
    print(piece, len(df), "bougies", flush=True)
    return chemin


def signaux_plus(args):
    chemin, name = args
    out, _ = rc.signaux((0, name), df=load_csv(chemin))  # frais Binance
    for g in out:
        g["x"][-1] = -1  # « autre marché », pour l'apprentissage seulement
    return out


def main():
    s = load_settings(env={})
    PLUS.mkdir(exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        chemins = list(ex.map(telecharger, PIECES))
    print("téléchargement terminé", flush=True)
    with ProcessPoolExecutor(10) as ex:
        base = [ex.submit(rc.signaux, (i, n)) for i in range(len(s.markets)) for n in rc.NAMES]
        plus = [ex.submit(signaux_plus, (c, n)) for c in chemins for n in rc.NAMES]
        results = [f.result() for f in base]
        tous = [g for out, _ in results for g in out]
    end = max(e for _, e in results)
    # BTC, ETH, SOL sont déjà dans les données du robot : on n'ajoute que leur passé plus ancien
    debut_base = {n: min(g["ts"] for g in tous if g["platform"] == n) for n in ("binance",)}
    recents = {"BTC", "ETH", "SOL"}
    extra = [g for f, c in zip(plus, [c for c in chemins for _ in rc.NAMES]) for g in f.result()
             if c.stem[:-4] not in recents or g["exit_ts"] < debut_base["binance"]]
    print(f"apprentissage : {len(tous)} signaux avant, {len(tous) + len(extra)} maintenant", flush=True)
    robot = sorted([g for g in tous if any(m.symbol == g["market"] and m.strategy == g["strategy"]
                                           for m in s.markets)], key=lambda g: (g["ts"], g["market"]))
    annees = []
    for k in range(4, 0, -1):
        debut, fin = end - k * rc.YEAR, end - (k - 1) * rc.YEAR
        train = [g for g in tous + extra if g["exit_ts"] < debut]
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
