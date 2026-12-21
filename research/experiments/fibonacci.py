"""Fibonacci contre les 3 stratégies du robot : mêmes 6 marchés, mêmes 5 ans, mêmes frais, en
bougies 1 jour, 4 h et 1 h. Une seule définition de Fibonacci, fixée avant tout résultat.

Achat (la vente est le miroir, sur le forex et l'or) :
  tendance     clôture au-dessus de la moyenne 200 ;
  mouvement    sur 50 bougies, un creux puis un sommet, écartés d'au moins 3 fois l'ATR ;
  repli        la bougie touche le niveau 50 % et clôture, en hausse, au-dessus du niveau 61,8 % ;
  stop         niveau 78,6 % (jamais enfoncé depuis le sommet) ;  objectif : extension 127,2 %.
"""
import pickle
from concurrent.futures import ProcessPoolExecutor

from research import simulation as rc
import numpy as np
from tradebot.backtest import load_csv
from tradebot.settings import load_settings
from tradebot.strategies import EXITS, REGISTRY
from tradebot.strategies.base import Signal
from tradebot.strategies.indicators import atr, ema

from research.experiments.diagnostic import CACHE, PAS
from research.common import grouper
from research.couts import doubler


def fibonacci(df, p, sides, atr_n=14):
    if len(df) < 200:
        return None
    bas, haut = df["low"].to_numpy(float)[-50:], df["high"].to_numpy(float)[-50:]
    cloture, ouverture = float(df["close"].iloc[-1]), float(df["open"].iloc[-1])
    moyenne = None
    for side, s in (("buy", 1), ("sell", -1)):
        if side not in sides:
            continue
        # en vente on retourne les prix : la même règle sert dans les deux sens
        h, b = (haut, bas) if s == 1 else (-bas, -haut)
        c, o = s * cloture, s * ouverture
        sommet = int(np.argmax(h))
        if sommet in (0, len(h) - 1):
            continue
        creux = float(b[:sommet].min())
        grand, ecart = float(h[sommet]), float(h[sommet]) - creux
        if not (c > o and b[-1] <= grand - 0.5 * ecart and c > grand - 0.618 * ecart
                and b[sommet + 1:].min() > grand - 0.786 * ecart):
            continue
        a = float(atr(df, atr_n).iloc[-1])
        if moyenne is None:
            moyenne = float(ema(df["close"], 200).iloc[-1])
        if not (ecart >= 3 * a and s * (cloture - moyenne) > 0):
            continue
        return Signal(side, cloture, s * (grand - 0.786 * ecart), s * (grand + 0.272 * ecart),
                      "repli de Fibonacci")
    return None


def calculer(args):
    index, heures = args
    garde = CACHE / f"fibo_{index}_{heures}.pkl"
    if garde.exists():
        return pickle.loads(garde.read_bytes())      # fichier écrit par ce script
    s = load_settings(env={})
    m = s.markets[index]
    df = load_csv(rc.DATA / f"{m.platform}_{m.symbol}.csv")
    if heures > 1:
        df = grouper(df, heures * 3600)
    # nom « mean_reversion » : stop et objectif fixes, sans stop suiveur
    REGISTRY["mean_reversion"], EXITS["mean_reversion"] = fibonacci, lambda *a: None
    out, end = rc.signaux((index, "mean_reversion"), df=df)
    nuit = s.costs.of(m.platform).financing_daily_pct / 2400
    for g in out:  # financement : rc compte UNE heure par bougie
        extra = g["entry"] * nuit * (g["exit_ts"] - g["ts"]) / 3600 * (1 - 1 / heures)
        g["unit"] -= extra
        g["r"] -= extra / abs(g["entry"] - g["stop"])
        g["strategy"] = "fibonacci"
    garde.write_bytes(pickle.dumps((out, end)))
    return out, end


def ligne(nom, trades, s):
    net = np.array([g["r"] for g in trades])
    frais = np.array([g["r"] - doubler(g, s)["r"] for g in trades])
    print(f"  {nom:15} {len(net):5} signaux, réussite {100 * (net > 0).mean():3.0f} %, avant frais "
          f"{(net + frais).mean():+.3f} R, frais {frais.mean():.3f} R, après frais {net.mean():+.3f} R")


def jouer(nom, signaux, end, s):
    def rejouer(liste):
        clos, gains = [], []
        for k in range(4, 0, -1):
            equity, c, _ = rc.simuler(liste, end - k * rc.YEAR, end - (k - 1) * rc.YEAR, s)
            clos += c
            gains.append((equity["binance"] - 100, equity["capital"] - 100))
        return np.array([t["r"] for t in clos]), gains

    signaux = sorted(signaux, key=lambda g: (g["ts"], g["market"]))
    r, gains = rejouer(signaux)
    nul = np.random.default_rng(1).choice(r - r.mean(), (50_000, len(r))).mean(axis=1)
    _, double = rejouer([doubler(g, s) for g in signaux])
    _, sans = rejouer([g for g in signaux if g["market"] != "GOLD"])
    print(f"  ROBOT {nom}: {len(r)} trades, R {r.mean():+.3f}, total $ "
          f"{sum(a + b for a, b in gains):+.1f}, Binance {sum(a for a, _ in gains):+.1f}, années "
          f"{[round(a + b, 1) for a, b in gains]}, chance {(nul >= r.mean()).mean():.3f}, frais "
          f"doublés $ {sum(a + b for a, b in double):+.1f}, sans l'or $ "
          f"{sum(a + b for a, b in sans):+.1f}", flush=True)


def main():
    s = load_settings(env={})
    pool = ProcessPoolExecutor(6)
    for nom, heures in PAS.items():
        res = list(pool.map(calculer, [(i, heures) for i in range(len(s.markets))]))
        anciens = [pickle.loads((CACHE / f"{i}_{n}_{heures}.pkl").read_bytes())
                   for i in range(len(s.markets)) for n in rc.NAMES]
        end = max(e for _, e in res)
        debut = end - 4 * rc.YEAR
        fibo = [g for out, _ in res for g in out if g["ts"] >= debut]
        autres = [g for _, out, _ in anciens for g in out if g["ts"] >= debut]
        print(f"\n=== bougies {nom} ===")
        for strat in rc.NAMES:
            ligne(strat, [g for g in autres if g["strategy"] == strat], s)
        ligne("FIBONACCI", fibo, s)
        jouer("actuel", [g for g in autres if any(
            m.symbol == g["market"] and m.strategy == g["strategy"] for m in s.markets)], end, s)
        jouer("Fibonacci", fibo, end, s)


if __name__ == "__main__":
    main()
