"""Le robot ENTIER rejoué sur les données : marchés ensemble, tailles, disjoncteurs et contrôles du
vrai code (Breakers, RiskAnalyst, position_size). Non rejouables : actualités, calendrier, IA.

Simplifications connues (voir COUTS.md) : capital mesuré sur les gains RÉALISÉS ; la pause
« baisse de 10 % » dure 24 h ; le plancher arrête l'année ; une suspension de stratégie est
jugée marché par marché (comme le moteur) ; une position par marché.
"""
from __future__ import annotations

from collections import Counter

import numpy as np

from research.common import DATA, YEAR, variables  # noqa: F401 - YEAR est relu par les expériences (rc.YEAR)
from tradebot import performance
from tradebot.analysts.base import AdvisorContext, run_chain
from tradebot.analysts.financial import FinancialAnalyst
from tradebot.analysts.news_watch import NewsWatch
from tradebot.analysts.risk_analyst import RiskAnalyst
from tradebot.backtest import load_csv
from tradebot.engine import CANDLES
from tradebot.risk.breakers import Breakers
from tradebot.risk.sizing import position_size
from tradebot.settings import load_settings
from tradebot.strategies import EXITS, REGISTRY

NAMES = list(REGISTRY)


def signaux(args, df=None, depuis=None):
    """Tous les signaux d'un couple marché-stratégie, avec leur issue et l'avis des contrôles
    qui ne dépendent que des prix."""
    index, name = args
    s = load_settings(env={})
    m = s.markets[index]
    if df is None:
        df = load_csv(DATA / f"{m.platform}_{m.symbol}.csv")
    X, _a = variables(df)
    costs = s.costs.of(m.platform)
    fee, half = costs.fee_pct / 100, costs.spread_pct / 200
    slip, fin = costs.stop_slippage_pct / 100, costs.financing_daily_pct / 2400
    params, atr_n = s.strategies.params(name), s.strategies.atr_period
    fin_a = FinancialAnalyst(s.analysts.financial, atr_n)
    choc = NewsWatch(s.analysts.news_watch, None, atr_n)
    trail = s.risk.trailing_stop
    o, h, low, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    ts, close_ts = df["ts"].to_numpy(int), df["close_ts"].to_numpy(int)

    def window(i):
        return df.iloc[max(0, i + 1 - CANDLES):i + 1]

    out = []
    for i in range(s.validation.warmup_candles - 1, len(df) - 1):
        if depuis is not None and close_ts[i] <= depuis:      # essai à blanc : rien d'antérieur
            continue
        sig = REGISTRY[name](window(i), params, list(m.sides), atr_n)
        if sig is None:
            continue
        sign = 1 if sig.side == "buy" else -1
        entry = o[i + 1] * (1 + sign * half)
        if not (sig.stop < entry < sig.target if sign == 1 else sig.target < entry < sig.stop):
            continue
        ctx = AdvisorContext(symbol=m.symbol, platform=m.platform, strategy=name, side=sig.side,
                             entry=sig.entry, stop=sig.stop, target=sig.target,
                             now=float(close_ts[i]), candles=window(i))
        refus = [v.advisor for v in run_chain([choc, fin_a], ctx, live=True) if v.blocked]
        stop, r, best, financing, exit_price, j = sig.stop, abs(entry - sig.stop), entry, 0.0, c[-1], len(df) - 1
        ouverte = True
        for k in range(i + 1, len(df) - 1):
            financing += entry * fin
            buy = sign == 1
            if (low[k] <= stop) if buy else (h[k] >= stop):
                fill = min(stop, o[k]) if buy else max(stop, o[k])
                exit_price, j, ouverte = fill * (1 - sign * slip), k, False
                break
            if (h[k] >= sig.target) if buy else (low[k] <= sig.target):
                exit_price, j, ouverte = sig.target, k, False
                break
            if EXITS[name](window(k), {"side": sig.side}, params, atr_n):
                exit_price, j, ouverte = o[k + 1], k, False
                break
            if trail.enabled and name in trail.strategies and r > 0:
                best = max(best, c[k]) if buy else min(best, c[k])
                if sign * (best - entry) >= trail.activate_r * r:
                    new = best - sign * trail.trail_r * r
                    if sign * (new - stop) > 0.1 * r:
                        stop = new
        exit_price *= 1 - sign * half
        unit = sign * (exit_price - entry) - (entry + exit_price) * fee - financing
        out.append({"market": m.symbol, "platform": m.platform, "strategy": name,
                    "side": sig.side, "ts": int(close_ts[i]), "exit_ts": int(close_ts[j]), "ouverte": ouverte,
                    "entry": float(entry), "stop": float(sig.stop), "target": float(sig.target),
                    "unit": float(unit), "r": float(unit / r), "refus": refus[:1],
                    "x": np.r_[X[i], sign, NAMES.index(name), index]})
    return out, int(ts[-1])


def simuler(signals, debut, fin, s, en_direct=False):
    """Une année : 100 $ par plateforme, vrais disjoncteurs et vrai analyste des risques."""
    clock = {"now": debut}
    br = Breakers(s.risk, clock=lambda: clock["now"])
    risk = RiskAnalyst(s.analysts.risk)
    v = s.validation
    equity = {"binance": 100.0, "capital": 100.0}
    history = {p: [] for p in equity}
    pause, stopped = dict.fromkeys(equity, 0.0), set()
    ouvertes, clos, refus, jour, n_jour = [], [], Counter(), None, 0
    suspendues: set[tuple] = set()

    def lire(platform, now):
        clock["now"] = now
        history[platform].append((now, equity[platform]))
        for e in br.update_equity(platform, equity[platform]):
            refus[f"événement {e}"] += 1
            if e == "regle1":
                pause[platform] = now + 86_400
            if e == "plancher":
                stopped.add(platform)

    def fermer(jusqua):
        for t in sorted([p for p in ouvertes if p["exit_ts"] <= jusqua], key=lambda p: p["exit_ts"]):
            ouvertes.remove(t)
            pnl = t["unit"] * t["qty"]
            equity[t["platform"]] += pnl
            clos.append(dict(t, pnl=pnl, ts_close=t["exit_ts"]))
            lire(t["platform"], t["exit_ts"])
            serie = [c["r"] for c in clos if (c["strategy"], c["market"]) == (t["strategy"], t["market"])]
            if (t["strategy"], t["market"]) not in suspendues and performance.breach(serie, None,
                                                                      s.risk.suspend_drawdown_r):
                suspendues.add((t["strategy"], t["market"]))
                refus[f"stratégie suspendue : {t['strategy']}"] += 1

    for p in equity:
        lire(p, debut)
    for g in signals:
        now, plat = g["ts"], g["platform"]
        if not debut <= now < fin:
            continue
        fermer(now)
        lire(plat, now)
        d = now // 86_400
        if d != jour:
            jour, n_jour = d, 0
        if plat in stopped:
            refus["plancher atteint"] += 1
            continue
        if now < pause[plat]:
            refus["pause après -10 %"] += 1
            continue
        if (g["strategy"], g["market"]) in suspendues:
            refus["stratégie suspendue (entrées)"] += 1
            continue
        if any(p["market"] == g["market"] for p in ouvertes):
            continue
        why = br.can_enter(plat, ouvertes, n_jour)
        if why:
            refus["disjoncteur : " + why.split(":")[0].split("(")[0].strip()] += 1
            continue
        fee = s.costs.of(plat).fee_pct / 100
        spread = g["entry"] * s.costs.of(plat).spread_pct / 100
        min_qty = v.capital_min_qty.get(g["market"], 0.0) if plat == "capital" else 0.0
        lev = v.capital_leverage.get(g["market"], 1.0) if plat == "capital" else 1.0
        qty, raison = position_size(equity[plat], g["entry"], g["stop"], spread, 2 * fee * g["entry"],
                                    s.risk.risk_per_trade_pct * br.size_multiplier(plat),
                                    s.risk.max_position_pct, min_qty,
                                    s.risk.small_account_max_risk_pct, s.risk.max_spread_to_stop, lev)
        if qty <= 0:
            refus["taille : " + raison.split("(")[0].strip()] += 1
            continue
        if g["refus"]:
            refus[f"conseiller {g['refus'][0]}"] += 1
            continue
        rp = qty * (abs(g["entry"] - g["stop"]) + 2 * fee * g["entry"]) / equity[plat] * 100
        ctx = AdvisorContext(symbol=g["market"], platform=plat, strategy=g["strategy"],
                             side=g["side"], entry=g["entry"], stop=g["stop"], target=g["target"],
                             now=float(now), candles=None, equity=equity[plat],
                             equity_24h=[e for t, e in history[plat] if t >= now - 86_400],
                             open_rows=ouvertes, trades=sorted(clos, key=lambda c: -c["ts_close"])[:50]
                             and [dict(c, ts=c["ts_close"]) for c in
                                  sorted(clos, key=lambda c: -c["ts_close"])[:50]],
                             risk_pct=rp)
        verdict = risk.review(ctx)
        if verdict.blocked:
            refus["risques : " + verdict.reason.split(" (")[0].split(" :")[0][:40]] += 1
            continue
        ouvertes.append(dict(g, qty=qty, exit_ts=2 ** 63 if en_direct and g["ouverte"] else g["exit_ts"]))
        n_jour += 1
    if en_direct:                       # essai à blanc : les positions ouvertes le restent
        fermer(2 ** 62)
        return equity, clos, refus, ouvertes
    fermer(float("inf"))
    return equity, clos, refus
