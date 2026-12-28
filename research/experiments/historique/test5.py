"""Rejoue les règles du robot sur 5 périodes de 12 mois + test de chance (rien n'est modifié)."""
import json
import sys
import time
from pathlib import Path
import numpy as np
from tradebot import stats
from tradebot.backtest import load_csv, run_backtest_real, verdict
from tradebot.settings import load_env, load_settings

data, symbol = Path(sys.argv[1]), sys.argv[2]
settings = load_settings(env={**load_env(), "TRADEBOT_MODE": "demo"})
m = next(x for x in settings.markets if x.symbol == symbol)
v = settings.validation
df = load_csv(data / f"{m.platform}_{m.symbol}.csv")
YEAR = 12 * 30.44 * 86_400
end = float(df["close_ts"].iloc[-1])
years, all_pnl, all_gross = [], [], []
for k in range(5, 0, -1):
    a, b = end - k * YEAR, end - (k - 1) * YEAR
    inside = df.index[(df["ts"] >= a) & (df["ts"] < b)]
    first, last = inside[0], inside[-1]
    part = df.iloc[max(0, first - v.warmup_candles + 1):last + 1].reset_index(drop=True)
    r = run_backtest_real(part, m, settings)
    pnl = r.pnls
    all_pnl += pnl
    all_gross += [t.pnl + t.fees + t.financing for t in r.trades]
    years.append({"debut": time.strftime("%Y-%m", time.gmtime(a)),
                  "fin": time.strftime("%Y-%m", time.gmtime(b)),
                  "trades": r.n, "pf": round(min(r.profit_factor, 99), 2),
                  "resultat_pct": round(r.pnl, 1),          # capital de départ = 100
                  "baisse_max": round(r.max_drawdown, 3),
                  "garder_pct": round((df["close"].iloc[last] / df["open"].iloc[first] - 1) * 100, 1),
                  "verdict": verdict(r, v.min_profit_factor, v.min_trades)})

# test de chance : quelle part de tirages d'une méthode SANS avantage (moyenne nulle) fait aussi bien ?
x = np.array(all_pnl)
rng = np.random.default_rng(1)
null = rng.choice(x - x.mean(), size=(20_000, len(x))).mean(axis=1)
out = {"marche": symbol, "strategie": m.strategy, "annees": years, "trades": len(x),
       "pf": round(stats.profit_factor(all_pnl), 2),
       "pf_avant_frais": round(stats.profit_factor(all_gross), 2),
       "somme_pct": round(float(x.sum()), 1),
       "chance": round(float((null >= x.mean()).mean()), 3)}
(data / f"resultat_{symbol}.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False))
