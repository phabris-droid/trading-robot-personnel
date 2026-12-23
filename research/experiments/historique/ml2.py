"""Modèle commun aux 6 marchés (4 h et 1 jour) + règles actuelles aux mêmes rythmes.
Fixé avant résultats : mêmes variables et modèle que ml.py, stop 2 ATR, objectif 3 ATR, seuil +0,10 R."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
import ml
from tradebot import stats
from tradebot.backtest import load_csv, run_backtest
from tradebot.settings import load_env, load_settings

MARCHES = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "EURUSD", "GBPUSD", "GOLD"]
TF = {"4h": (14_400, 48), "1j": (86_400, 20)}


def charger(data, m, secondes):
    df = load_csv(data / f"{m.platform}_{m.symbol}.csv")
    g = df.groupby(df["ts"] // secondes)
    return g.agg(ts=("ts", "first"), close_ts=("close_ts", "last"), open=("open", "first"),
                 high=("high", "max"), low=("low", "min"), close=("close", "last"),
                 volume=("volume", "sum")).reset_index(drop=True)


def bilan(nom, gains_par_annee, unite):
    x = np.array([g for a in gains_par_annee for g in a])
    if len(x) < 10:
        return f"{nom}: trop peu de trades ({len(x)})"
    nul = np.random.default_rng(1).choice(x - x.mean(), (20_000, len(x))).mean(axis=1)
    pos = sum(sum(a) > 0 for a in gains_par_annee)
    return (f"{nom}: {len(x)} trades, PF {stats.profit_factor(list(x)):.2f}, total {x.sum():+.1f} {unite}, "
            f"années gagnantes {pos}/{len(gains_par_annee)}, chance {float((nul >= x.mean()).mean()):.3f}, "
            f"par année {[round(float(sum(a)), 1) for a in gains_par_annee]}")


def modele(args):
    data, tf = args
    s = load_settings(env={**load_env(), "TRADEBOT_MODE": "demo"})
    secondes, ml.HOLD = TF[tf]
    jeux = {}
    for m in s.markets:
        if m.symbol not in MARCHES:
            continue
        df = charger(data, m, secondes)
        X, a = ml.features(df)
        X = X[:, :-2] if tf == "1j" else X                 # heure et jour : inutiles en journalier
        sens = [1 if v == "buy" else -1 for v in m.sides]
        jeux[m.symbol] = (X, df["ts"].to_numpy(float), df["close_ts"].to_numpy(float),
                          {d: ml.issues(df, a, d, s.costs.of(m.platform)) for d in sens})
    end = max(j[1][-1] for j in jeux.values())
    gains = {m: [] for m in jeux}
    for k in range(4, 0, -1):
        debut, fin = end - k * ml.YEAR, end - (k - 1) * ml.YEAR
        modeles = {}
        for d in (1, -1):
            Xs, ys = [], []
            for X, ts, cts, res in jeux.values():
                if d not in res:
                    continue
                r, out = res[d]
                # seulement les issues entièrement connues avant le début du test
                ok = ~np.isnan(r) & (cts[out] < debut)
                Xs.append(X[ok])
                ys.append(np.clip(r[ok], -1.5, 2.0))
            modeles[d] = HistGradientBoostingRegressor(
                max_depth=3, learning_rate=0.03, max_iter=150, min_samples_leaf=200,
                random_state=1).fit(np.vstack(Xs), np.concatenate(ys))
        for nom, (X, ts, cts, res) in jeux.items():
            test = np.where((ts >= debut) & (ts < fin))[0]
            pred = {d: modeles[d].predict(X[test]) for d in res}
            annee, libre = [], 0
            for p, i in enumerate(test):
                d = max(res, key=lambda d: pred[d][p])
                if i < libre or pred[d][p] <= ml.SEUIL or np.isnan(res[d][0][i]):
                    continue
                annee.append(res[d][0][i])
                libre = res[d][1][i]
            gains[nom].append(annee)
    lignes = [bilan(f"MODELE {tf} {m}", gains[m], "R") for m in jeux]
    ensemble = [sum((gains[m][k] for m in jeux), []) for k in range(4)]
    return "\n".join(lignes + [bilan(f"MODELE {tf} LES 6 ENSEMBLE", ensemble, "R")])


def regle(args):
    data, symbol, tf = args
    s = load_settings(env={**load_env(), "TRADEBOT_MODE": "demo"})
    s = s.model_copy(update={"validation": s.validation.model_copy(update={"warmup_candles": 210})})
    m = next(x for x in s.markets if x.symbol == symbol)
    df = charger(data, m, TF[tf][0])
    trades = run_backtest(df, m, s, start_equity=1000.0).trades
    if not trades:
        return f"REGLE {tf} {symbol}: aucun trade"
    end = float(df["close_ts"].iloc[-1])
    annees = [[t.pnl / 10 for t in trades
               if end - k * ml.YEAR <= t.entry_ts < end - (k - 1) * ml.YEAR] for k in range(4, 0, -1)]
    return bilan(f"REGLE {tf} {symbol} ({m.strategy})", annees, "%")


if __name__ == "__main__":
    data = Path(sys.argv[1])
    with ProcessPoolExecutor(8) as ex:
        a = ex.map(modele, [(data, t) for t in TF])
        b = ex.map(regle, [(data, m, t) for t in TF for m in MARCHES])
        for ligne in list(a) + list(b):
            print(ligne, flush=True)
