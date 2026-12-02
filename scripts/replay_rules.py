"""Rejeu des règles de pause (décision D2) sur l'historique : QUAND chaque règle se serait
déclenchée, et ce qu'elle aurait changé. Aucun compte, aucun ordre, aucun réglage.

1. Binance : le VRAI moteur (scripts/simulate.py) rejoué heure par heure, avec la règle 2
   puis sans elle (mêmes prix, mêmes paramètres) : début, fin et durée de chaque pause.
2. Tous les marchés en cache (Capital.com compris) : dates de la règle 2 « par actif », et
   variation du prix pendant la pause (positive = la pause a fait manquer une hausse).

    python scripts/replay_rules.py [--capital 100] [--out data/audits/rejeu-regles.md]

Données : data/history/ (remplies par scripts/validate_markets.py).
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import simulate as sim

from tradebot.backtest import load_csv
from tradebot.logs import utf8_console
from tradebot.risk import rules
from tradebot.settings import load_settings

HISTORY = Path("data/history")
ADD = re.compile(r"^pause (règle 1|règle 2|plancher|système) : (\S+)")
LIFT = re.compile(r"^(\S+) : (règle 1|règle 2) levée")


def day(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M")


def pauses(events: list[dict]) -> list[tuple[float, float | None, str, str]]:
    """(début, fin ou None, origine, cible) à partir du journal du moteur."""
    running: dict[tuple[str, str], float] = {}
    out: list[tuple[float, float | None, str, str]] = []
    for e in sorted(events, key=lambda x: x["ts"]):
        if m := ADD.match(e["message"]):
            running.setdefault((m[1], m[2]), e["ts"])
        elif m := LIFT.match(e["message"]):
            start = running.pop((m[2], m[1]), None)
            if start is not None:
                out.append((start, e["ts"], m[2], m[1]))
    out += [(ts, None, origin, target) for (origin, target), ts in running.items()]
    return sorted(out)


def drawdown(curve) -> float:
    peak = worst = 0.0
    for _, v in curve:
        peak = max(peak, v)
        worst = max(worst, (peak - v) / peak * 100 if peak else 0.0)
    return worst


def run(settings, data, capital: float) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        res = sim.simulate(settings, data, capital, Path(tmp) / "tradebot_demo.db")
        j = res["journal"]
        trades = j.recent_trades(100_000)
        out = {"final": res["curve"][-1][1], "dd": drawdown(res["curve"]), "trades": len(trades),
               "pauses": pauses(j.events_since(0)), "start": res["start"], "end": res["end"]}
        j.close()
    return out


def rule2_dates(df, n: int, hours: float) -> list[tuple[float, float]]:
    """(instant, variation du prix en % pendant la pause) ; un nouveau déclenchement n'est
    compté qu'après la fin de la pause précédente."""
    closes = df["close"].astype(float).to_numpy()
    stamps = df["close_ts"].to_numpy()
    out, blocked_until = [], 0.0
    daily: list[tuple[str, float]] = []
    for d, c in rules.daily_closes(df, float(stamps[-1]) + 86_400):
        daily.append((d, c))
        ts = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=UTC).timestamp() + 86_400
        if ts < blocked_until or rules.down_streak(daily[-(n + 2):]) < n:
            continue
        blocked_until = ts + hours * 3600
        after = stamps <= blocked_until
        out.append((ts, (float(closes[after][-1]) / c - 1) * 100))
    return out


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    ap = argparse.ArgumentParser(description="Rejeu des règles de pause (D2)")
    ap.add_argument("--capital", type=float, default=100.0)
    ap.add_argument("--out", default="data/audits/rejeu-regles.md")
    args = ap.parse_args(argv)
    s = load_settings(env={})
    r = s.risk.rules
    data = {m.symbol: load_csv(HISTORY / f"binance_{m.symbol}.csv") for m in s.markets
            if m.platform == "binance" and m.enabled
            and (HISTORY / f"binance_{m.symbol}.csv").exists()}
    if not data:
        print("Aucun historique : lancer d'abord scripts/validate_markets.py", file=sys.stderr)
        return 1
    off = s.model_copy(update={"risk": s.risk.model_copy(update={
        "rules": r.model_copy(update={"down_days_scope": "aucun"})})})   # règle 2 désactivée
    t0 = time.time()
    with_, without = run(s, data, args.capital), run(off, data, args.capital)
    lines = ["# Rejeu des règles de pause (décision D2)", "",
             f"Période : {day(with_['start'])} → {day(with_['end'])} UTC, capital de départ "
             f"{args.capital:g} $, moteur complet, Binance ({', '.join(data)}).", "",
             "## Effet sur le résultat", "",
             "| | Avec règle 2 | Sans règle 2 |", "|---|---|---|",
             f"| Capital final | {with_['final']:.2f} $ | {without['final']:.2f} $ |",
             f"| Baisse maximale | {with_['dd']:.1f} % | {without['dd']:.1f} % |",
             f"| Trades | {with_['trades']} | {without['trades']} |", "",
             "## Déclenchements (moteur, Binance)", "",
             "| Règle | Déclenchements | Encore en pause à la fin | Durée moyenne |",
             "|---|---|---|---|"]
    for origin in (rules.REGLE1, rules.REGLE2, rules.PLANCHER):
        ps = [p for p in with_["pauses"] if p[2] == origin]
        done = [(e - b) / 3600 for b, e, _, _ in ps if e is not None]
        mean = f"{sum(done) / len(done):.0f} h" if done else "—"
        lines.append(f"| {origin} | {len(ps)} | {len(ps) - len(done)} | {mean} |")
    lines += ["", "| Début (UTC) | Fin (UTC) | Règle | Cible |", "|---|---|---|---|"]
    lines += [f"| {day(b)} | {day(e) if e else 'en cours'} | {o} | {c} |"
              for b, e, o, c in with_["pauses"]]
    lines += ["", f"## Règle 2 par actif ({r.down_days} jours de baisse, pause "
              f"{r.down_days_pause_hours:g} h minimum)", "",
              "| Marché | Déclenchements | Prix pendant la pause (moyenne) | Pauses où le prix "
              "a continué de baisser |", "|---|---|---|---|"]
    for m in s.markets:
        path = HISTORY / f"{m.platform}_{m.symbol}.csv"
        if not path.exists():
            continue
        hits = rule2_dates(load_csv(path), r.down_days, r.down_days_pause_hours)
        if hits:
            mean_move = sum(x for _, x in hits) / len(hits)
            down = sum(x < 0 for _, x in hits)
            lines.append(f"| {m.symbol} | {len(hits)} | {mean_move:+.2f} % | {down}/{len(hits)} |")
        else:
            lines.append(f"| {m.symbol} | 0 | — | — |")
    lines += ["", "> Données passées : ce rejeu montre quand les règles agissent, pas une "
              "promesse de gain. Capital.com n'est rejoué que pour la règle 2 par actif.",
              f"> Calculé en {time.time() - t0:.0f} s."]
    text = "\n".join(lines)
    print(text)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
