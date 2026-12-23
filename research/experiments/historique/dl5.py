"""Télécharge 5 ans de bougies 1 h (lecture seule) dans un dossier à part."""
import sys
import time
from pathlib import Path
import httpx
from tradebot.backtest import binance_history, save_csv
from tradebot.brokers.capital import CapitalCFD
from tradebot.settings import load_env, load_settings

out, platform = Path(sys.argv[1]), sys.argv[2]
out.mkdir(parents=True, exist_ok=True)
env = {**load_env(), "TRADEBOT_MODE": "demo"}
settings = load_settings(env=env)
assert settings.mode == "demo"
end = time.time()
start = end - 60 * 30.44 * 86_400 - 30 * 86_400   # 5 ans + marge de démarrage

for m in settings.markets:
    if not m.enabled or m.platform != platform:
        continue
    try:
        if platform == "binance":
            df = binance_history(httpx.Client(), settings.platforms.binance.market_data_url,
                                 m.symbol, start, end)
        else:
            df = CapitalCFD.from_settings(settings, env).history(m.symbol, start, end)
    except Exception as exc:  # noqa: BLE001 - script historique : on note l'échec et on continue
        print(m.symbol, "ECHEC", type(exc).__name__, str(exc)[:300], flush=True)
        continue
    save_csv(df, out / f"{m.platform}_{m.symbol}.csv")
    gaps = df["ts"].diff()
    print(m.symbol, len(df), time.strftime("%Y-%m-%d", time.gmtime(df["ts"].iloc[0])),
          time.strftime("%Y-%m-%d", time.gmtime(df["ts"].iloc[-1])),
          "trou max (jours)", round(gaps.max() / 86400, 1), flush=True)

