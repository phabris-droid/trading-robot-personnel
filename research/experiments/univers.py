"""Prix d'un jour de TOUTES les paires USDT de Binance, délistées comprises (statut BREAK), pour
mesurer le biais du survivant. Prix publics, aucune clé. Cache : donnees_5_ans/univers/.

    python -m research.experiments.univers
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd

from research.common import DATA

DOSSIER = DATA / "univers"
URL = "https://data-api.binance.vision/api/v3"
# stables, monnaies fiat et jetons à levier : ils ne peuvent pas « casser » comme une crypto
EXCLUS = {"USDC", "BUSD", "TUSD", "FDUSD", "USDP", "DAI", "USDS", "PAX", "SUSD", "UST", "USTC",
          "EUR", "GBP", "AUD", "TRY", "BRL", "RUB", "UAH", "NGN", "PAXG", "AEUR", "EURI",
          "XUSD", "USD1", "BFUSD", "USDE", "USDSB", "VAI", "RLUSD", "RWUSD", "USDSOLD", "U", "KGST"}


def paires(http) -> dict[str, str]:
    r = http.get(f"{URL}/exchangeInfo", timeout=60)
    r.raise_for_status()
    out = {}
    for s in r.json()["symbols"]:
        base = s["baseAsset"]
        if s["quoteAsset"] != "USDT" or base in EXCLUS:
            continue
        if base.endswith(("UP", "DOWN", "BULL", "BEAR")) and base not in ("JUP", "SYRUP"):
            continue
        out[s["symbol"]] = s["status"]
    return out


def telecharger(http, symbole: str, dossier=DOSSIER) -> None:
    chemin = dossier / f"{symbole}.csv"
    if chemin.exists():
        return
    lignes, debut = [], 0
    while True:
        for essai in range(5):
            try:
                r = http.get(f"{URL}/klines", timeout=30, params={"symbol": symbole, "interval": "1d",
                                                                  "startTime": debut, "limit": 1000})
                r.raise_for_status()
                break
            except httpx.HTTPError:
                if essai == 4:
                    raise
                time.sleep(2 * (essai + 1))
        lot = r.json()
        lignes += [[k[0] // 1000, *(float(x) for x in k[1:5]), float(k[7])] for k in lot]
        if len(lot) < 1000:
            break
        debut = lot[-1][0] + 86_400_000
    pd.DataFrame(lignes, columns=["ts", "open", "high", "low", "close", "volume_usdt"]).to_csv(
        chemin, index=False)


def main():
    DOSSIER.mkdir(parents=True, exist_ok=True)
    with httpx.Client() as http:
        toutes = paires(http)
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(lambda s: telecharger(http, s), toutes))
    pd.Series(toutes, name="statut").rename_axis("symbole").to_csv(DOSSIER / "_statuts.txt")
    print(f"{len(toutes)} paires USDT, dont {sum(v != 'TRADING' for v in toutes.values())} "
          "arrêtées ou délistées")


if __name__ == "__main__":
    main()
