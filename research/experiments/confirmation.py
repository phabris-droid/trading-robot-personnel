"""La cassure en 1 jour sur les 13 cryptos qui n'ont PAS servi à la repérer. Critères fixés avant :
A gagner après frais ; B gagner au moins 3 années sur 4 ; C moins de 5 chances sur 100 de hasard
(mois tirés en bloc, les cryptos montant ensemble) ; D gagner avec des frais doublés ;
E faire mieux que des achats sans condition (mêmes stop, objectif et sortie)."""
from concurrent.futures import ProcessPoolExecutor

from research import simulation as rc
import numpy as np
from tradebot.backtest import load_csv
from tradebot.settings import load_settings
from tradebot.strategies import REGISTRY
from tradebot.strategies.base import Signal
from tradebot.strategies.indicators import atr

from research.common import grouper
from research.couts import doubler


def toujours(df, p, sides, atr_n=14):
    a, prix = atr(df, atr_n).iloc[-1], df["close"].iloc[-1]
    return Signal("buy", prix, prix - p["stop_atr"] * a, prix + p["target_atr"] * a, "témoin")


def calculer(args):
    chemin, temoin = args
    vraie = REGISTRY["breakout"]
    if temoin:
        REGISTRY["breakout"] = toujours
    try:
        out, end = rc.signaux((0, "breakout"), df=grouper(load_csv(chemin), 86_400))
    finally:
        REGISTRY["breakout"] = vraie
    libre, trades = 0, []
    for g in out:                                # une seule position à la fois par crypto
        if g["ts"] >= libre and not g["ouverte"]:
            trades.append(dict(g, market=chemin.stem))
            libre = g["exit_ts"]
    return temoin, trades, end


def main():
    s = load_settings(env={})
    chemins = [c for c in sorted((rc.DATA / "plus").glob("*.csv"))
               if c.stem not in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]
    with ProcessPoolExecutor(11) as ex:
        res = list(ex.map(calculer, [(c, t) for t in (False, True) for c in chemins]))
    end = max(e for _, _, e in res)
    debut = end - 4 * rc.YEAR
    vrai = [g for t, tr, _ in res if not t for g in tr if g["ts"] >= debut]
    temoin = [g for t, tr, _ in res if t for g in tr if g["ts"] >= debut]
    r = np.array([g["r"] for g in vrai])
    annees = [np.mean([g["r"] for g in vrai if end - k * rc.YEAR <= g["ts"] < end - (k - 1) * rc.YEAR])
              for k in range(4, 0, -1)]
    mois = {}
    for g in vrai:
        mois.setdefault(int(g["ts"] // (30.44 * 86_400)), []).append(g["r"])
    sommes = np.array([sum(v) for v in mois.values()])
    nombres = np.array([len(v) for v in mois.values()])
    tirage = np.random.default_rng(1).integers(0, len(sommes), (50_000, len(sommes)))
    moyennes = sommes[tirage].sum(axis=1) / nombres[tirage].sum(axis=1)
    doubles = np.mean([doubler(g, s)["r"] for g in vrai])
    print(f"{len(chemins)} cryptos, {len(r)} trades, réussite {100 * (r > 0).mean():.0f} %")
    print(f"A après frais : {r.mean():+.3f} R")
    print("B par année : " + ", ".join(f"{a:+.3f}" for a in annees))
    print(f"C chance de hasard : {(moyennes <= 0).mean():.3f}")
    print(f"D frais doublés : {doubles:+.3f} R")
    print(f"E témoin sans condition : {np.mean([g['r'] for g in temoin]):+.3f} R sur {len(temoin)} trades")


if __name__ == "__main__":
    main()
