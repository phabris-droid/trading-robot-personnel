"""Suivi prospectif de la cassure en 1 jour : la règle, figée, rejouée sur les données POSTÉRIEURES au
gel des critères (docs/CRITERES_ESSAI_A_BLANC.md), sur une liste de 16 cryptos figée elle aussi.

    python -m research.experiments.suivi            # télécharge les prix à jour, affiche l'état
    python -m research.experiments.suivi --histoire # mêmes mesures sur le passé (référence)
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime

import httpx
import numpy as np
import pandas as pd
from tradebot.settings import load_settings

from research import stats
from research.common import DATA
from research.experiments import univers
from research.couts import doubler
from research.experiments.controle_desk import J, drawdown, rejouer, series

SUIVI = DATA / "suivi"      # à part : le suivi ne modifie pas les données de l'analyse

# 16 paires USDT les plus échangées des 365 jours précédant le 21 déc. 2026, figées
LISTE: tuple[str, ...] = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT",
    "ZECUSDT", "BNBUSDT", "DOGEUSDT", "NEARUSDT",
    "SUIUSDT", "PEPEUSDT", "TRXUSDT", "ADAUSDT",
    "TAOUSDT", "WLDUSDT", "UNIUSDT", "ENAUSDT")
GEL = int(datetime(2026, 12, 22, tzinfo=UTC).timestamp())
PLACES = 2          # le robot n'ouvre pas plus de 2 achats crypto à 1 % (plafond de 2 % du groupe)


def prendre(trades: list[dict]) -> list[dict]:
    """Trades qu'un portefeuille limité à PLACES positions aurait réellement pris."""
    ouverts, pris = [], []
    for t in sorted(trades, key=lambda t: t["ts"]):
        ouverts = [f for f in ouverts if f > t["ts"]]
        if len(ouverts) < PLACES:
            ouverts.append(t["exit_ts"])
            pris.append(t)
    return pris


def resume(trades: list[dict], depuis: int, jusqu: int) -> str:
    ans = max((jusqu - depuis) / (365.25 * J), 1 / 365)
    if len(trades) < 2:
        return f"{len(trades)} trade(s) fermé(s) depuis le gel : rien à mesurer."
    r = np.array([t["r"] for t in trades])
    pris = prendre(trades)
    courbe = np.cumsum([0.0] + [t["r"] for t in sorted(pris, key=lambda t: t["exit_ts"])])
    mois = [int(t["ts"] // (30.44 * J)) for t in trades]
    return (f"signaux : {len(r)} trades, moyenne {r.mean():+.3f} R, t = {stats.stat_t(r):+.2f}, "
            f"hasard {stats.chance_par_blocs(r, mois):.3f}\n"
            f"portefeuille limité ({PLACES} places, 100 $, 1 $ risqué) : {len(pris)} trades, "
            f"{courbe[-1]:+.1f} $ soit {courbe[-1] / ans:+.1f} $/an, baisse maximale "
            f"{drawdown(courbe):.1f} $")


def garder_btc(depuis: int, jusqu: int) -> str:
    """Acheter 100 $ de BTC au début de la période et ne plus y toucher."""
    b = pd.read_csv(SUIVI / "BTCUSDT.csv")
    b = b[(b["ts"] >= depuis) & (b["ts"] < jusqu)]
    if b.empty:
        return "acheter-et-garder BTC : pas encore de journée complète depuis le gel"
    v = 100 * b["close"] / b["open"].iloc[0]
    ans = len(b) / 365.25
    creux = float((1 - v / v.cummax().clip(lower=100)).max())
    return (f"acheter-et-garder 100 $ de BTC : {v.iloc[-1] - 100:+.1f} $ en {ans:.1f} an(s), "
            f"baisse maximale {100 * creux:.0f} %")


def main(histoire: bool = False):
    s = load_settings(env={})
    p = s.strategies.params("breakout")
    SUIVI.mkdir(parents=True, exist_ok=True)
    with httpx.Client() as http:
        for sym in LISTE:
            if not histoire:
                (SUIVI / f"{sym}.csv").unlink(missing_ok=True)            # prix à jour
            univers.telecharger(http, sym, SUIVI)
    maintenant = int(datetime.now(UTC).timestamp())
    depuis = 0 if histoire else GEL
    trades, fin = [], maintenant - maintenant % J
    for sym in LISTE:
        for morceau, mort in series(SUIVI / f"{sym}.csv", fin):
            if not mort:                          # la dernière bougie téléchargée est en cours
                morceau = morceau[morceau["ts"] <= fin].reset_index(drop=True)
            trades += [t for t in rejouer(morceau, p, s, mort) if t["ts"] > depuis]
    debut = min((t["ts"] for t in trades), default=depuis) if histoire else depuis
    print(resume(trades, debut, fin))
    if len(trades) >= 2:
        print(f"moyenne avec frais doublés : {np.mean([doubler(t, s)['r'] for t in trades]):+.3f} R")
    print(garder_btc(debut - debut % J, fin))


if __name__ == "__main__":
    main("--histoire" in sys.argv)
