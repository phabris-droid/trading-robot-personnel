"""Essai d'apprentissage automatique, hors robot. Choix fixés AVANT de voir les résultats :
modèle, variables, stop 2 ATR, objectif 3 ATR, 48 bougies max, seuil +0,10 R prévu.
Apprentissage sur le passé seulement, jugement sur les 12 mois suivants jamais vus."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from tradebot.backtest import load_csv
from tradebot.settings import load_env, load_settings
from tradebot.strategies.indicators import adx, atr, ema, rsi

YEAR = 12 * 30.44 * 86_400
STOP, TARGET, HOLD, SEUIL = 2.0, 3.0, 48, 0.10


def features(df):
    c, a = df["close"], atr(df, 14)
    f = {f"ret{n}": (c - c.shift(n)) / a for n in (1, 3, 6, 12, 24, 72, 168)}
    f.update({f"ema{n}": (c - ema(c, n)) / a for n in (20, 50, 200)})
    f["rsi"] = rsi(c, 14)
    f["adx"] = adx(df, 14)
    f["vol"] = a / a.rolling(100).mean()
    for n in (20, 100):
        lo, hi = df["low"].rolling(n).min(), df["high"].rolling(n).max()
        f[f"pos{n}"] = (c - lo) / (hi - lo)
    f["volume"] = df["volume"] / df["volume"].rolling(100).mean()
    heure = pd.to_datetime(df["ts"], unit="s").dt
    f["heure"], f["jour"] = heure.hour, heure.dayofweek
    return pd.DataFrame(f).replace([np.inf, -np.inf], np.nan).to_numpy(float), a.to_numpy()


def issues(df, a, sens, costs):
    """R net de chaque entrée possible (ouverture suivante) et indice de sortie."""
    o, h, low, c, ts = (df[k].to_numpy(float) for k in ("open", "high", "low", "close", "ts"))
    n = len(df)
    r, out = np.full(n, np.nan), np.zeros(n, int)
    fee, spread = costs.fee_pct / 100, costs.spread_pct / 100
    slip, fin = costs.stop_slippage_pct / 100, costs.financing_daily_pct / 100 / 86_400
    for i in range(n - HOLD - 1):
        if not a[i] > 0:
            continue
        e, risk = o[i + 1], STOP * a[i]
        stop, target = e - sens * risk, e + sens * TARGET * a[i]
        x, j, hit_stop = c[i + HOLD], i + HOLD, False
        for k in range(i + 1, i + HOLD + 1):
            if (low[k] <= stop) if sens == 1 else (h[k] >= stop):
                x = min(stop, o[k]) if sens == 1 else max(stop, o[k])
                j, hit_stop = k, True
                break
            if (h[k] >= target) if sens == 1 else (low[k] <= target):
                x, j = target, k
                break
        cout = e * (2 * fee + spread + (slip if hit_stop else 0) + fin * (ts[j] - ts[i + 1] + 3600))
        r[i], out[i] = (sens * (x - e) - cout) / risk, j
    return r, out


def quatre_heures(df):
    g = df.groupby(df["ts"] // 14_400)
    return g.agg(ts=("ts", "first"), close_ts=("close_ts", "last"), open=("open", "first"),
                 high=("high", "max"), low=("low", "min"), close=("close", "last"),
                 volume=("volume", "sum")).reset_index(drop=True)


def essai(args):
    data, symbol, tf = args
    s = load_settings(env={**load_env(), "TRADEBOT_MODE": "demo"})
    m = next(x for x in s.markets if x.symbol == symbol)
    df = load_csv(data / f"{m.platform}_{m.symbol}.csv")
    if tf == "4h":
        df = quatre_heures(df)
    X, a = features(df)
    ts = df["ts"].to_numpy(float)
    end = ts[-1]
    sens_list = [1 if x == "buy" else -1 for x in m.sides]
    res = {d: issues(df, a, d, s.costs.of(m.platform)) for d in sens_list}
    annees, tous = [], []
    for k in range(4, 0, -1):                       # la 1re année ne sert qu'à apprendre
        debut, fin = end - k * YEAR, end - (k - 1) * YEAR
        test = np.where((ts >= debut) & (ts < fin))[0]
        coupe = test[0] - HOLD - 1                  # aucune issue qui déborde sur le test
        pred = {}
        for d in sens_list:
            r = res[d][0]
            train = np.where(~np.isnan(r[:coupe]))[0]
            model = HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                                  min_samples_leaf=200, random_state=1)
            model.fit(X[train], np.clip(r[train], -1.5, 2.0))
            pred[d] = model.predict(X[test])
        gains, libre = [], 0
        for p, i in enumerate(test):
            d = max(sens_list, key=lambda d: pred[d][p])
            if i < libre or pred[d][p] <= SEUIL or np.isnan(res[d][0][i]):
                continue
            gains.append(res[d][0][i])
            libre = res[d][1][i]
        tous += gains
        annees.append(f"{sum(gains):+.0f}R/{len(gains)}")
    x = np.array(tous)
    if len(x) < 2:
        return f"{symbol:8} {tf}: {len(x)} trades  {annees}"
    nul = np.random.default_rng(1).choice(x - x.mean(), (20_000, len(x))).mean(axis=1)
    return (f"{symbol:8} {tf}: {len(x):5} trades, moyenne {x.mean():+.3f} R, total {x.sum():+7.1f} R, "
            f"chance {float((nul >= x.mean()).mean()):.3f}  {annees}")


if __name__ == "__main__":
    data = Path(sys.argv[1])
    taches = [(data, m, tf) for tf in ("1h", "4h")
              for m in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "EURUSD", "GBPUSD", "GOLD")]
    with ProcessPoolExecutor(6) as ex:
        for ligne in ex.map(essai, taches):
            print(ligne, flush=True)
