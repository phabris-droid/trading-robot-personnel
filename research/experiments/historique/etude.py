"""Diagnostic (aucun réglage cherché) : comportement des marchés et origine des pertes."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
from tradebot.backtest import load_csv, run_backtest_real
from tradebot.settings import load_env, load_settings
from tradebot.strategies.indicators import atr

DATA = Path(sys.argv[1]) if len(sys.argv) > 1 else None
YEAR = 12 * 30.44 * 86_400


def etude(args):
    data, symbol = args
    s = load_settings(env={**load_env(), "TRADEBOT_MODE": "demo"})
    m = next(x for x in s.markets if x.symbol == symbol)
    df = load_csv(data / f"{m.platform}_{m.symbol}.csv")
    end = float(df["close_ts"].iloc[-1])
    lr = np.log(df["close"]).diff().dropna().to_numpy()
    vr = {q: round(float(np.convolve(lr, np.ones(q), "valid").var() / (q * lr.var())), 2)
          for q in (4, 24, 120)}
    c = s.costs.of(m.platform)
    aller_retour = (2 * c.fee_pct + c.spread_pct) / 100
    stop = s.strategies.params(m.strategy)["stop_atr"] * atr(df, s.strategies.atr_period) / df["close"]
    trades = []
    for k in range(5, 0, -1):
        inside = df.index[(df["ts"] >= end - k * YEAR) & (df["ts"] < end - (k - 1) * YEAR)]
        part = df.iloc[max(0, inside[0] - s.validation.warmup_candles + 1):inside[-1] + 1]
        trades += run_backtest_real(part.reset_index(drop=True), m, s).trades

    def bilan(sel):
        return f"{len(sel)} trades, {sum(t.pnl for t in sel):+.1f}"

    lignes = [f"== {symbol} ({m.strategy}) ==",
              f"tendance(>1)/retour(<1) 4h,24h,120h : {vr}",
              f"stop médian {stop.median() * 100:.2f} % du prix ; frais = {aller_retour / stop.median():.2f} du risque"]
    for r in ("stop", "objectif", "sortie anticipée"):
        lignes.append(f"  sortie {r} : {bilan([t for t in trades if t.reason == r])}")
    for side in ("buy", "sell"):
        lignes.append(f"  sens {side} : {bilan([t for t in trades if t.side == side])}")
    h = np.array([(t.exit_ts - t.entry_ts) / 3600 for t in trades])
    lignes.append(f"  durée médiane {np.median(h):.0f} h")
    return "\n".join(lignes)


if __name__ == "__main__":
    markets = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "EURUSD", "GBPUSD", "GOLD"]
    with ProcessPoolExecutor(6) as ex:
        print("\n".join(ex.map(etude, [(DATA, x) for x in markets])))
