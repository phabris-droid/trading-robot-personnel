"""Alerte + analyse détaillée de chaque événement des règles automatiques (décision D2).

Contenu : l'événement et sa cause, l'actif, le prix, le gain ou la perte (% et $) depuis le
départ, la baisse depuis le plus haut, les positions ouvertes avec leurs stops, les
indicateurs (tendance, RSI, volatilité ATR, volume), les dernières décisions du robot, l'état
(pause : oui/non et origines), ce que le robot va faire ensuite et les commandes disponibles.

Version calculée toujours produite ; si une clé Anthropic est configurée, Claude la reformule
en français clair (données entre balises, jamais d'instruction suivie). Aucun secret.
"""
from __future__ import annotations

import math
from collections.abc import Callable

import pandas as pd

from tradebot.strategies.indicators import atr, ema, rsi

COMMANDS = ("Commandes : ⏸ Pause des entrées (/pause) · ▶ Reprendre (/reprendre) · "
            "■ Arrêt d'urgence (/urgence puis taper ARRÊT) · ouverture forcée pendant une "
            "pause : /ouvrir <actif> [achat|vente]")


def indicators(df: pd.DataFrame | None) -> str:
    """Tendance (clôture et EMA 50), RSI 14, volatilité ATR 14 (% du prix), volume relatif."""
    if df is None or len(df) < 60:
        return "indicateurs : historique insuffisant"
    close = df["close"].astype(float)
    last = float(close.iloc[-1])
    e50 = ema(close, 50)
    slope = float(e50.iloc[-1] - e50.iloc[-4])
    trend = ("haussière" if last > e50.iloc[-1] and slope > 0
             else "baissière" if last < e50.iloc[-1] and slope < 0 else "indécise")
    r = float(rsi(close, 14).iloc[-1])
    a = float(atr(df, 14).iloc[-1])
    vol = df["volume"].astype(float)
    avg = float(vol.iloc[-21:-1].mean())
    vol_txt = (f"volume {float(vol.iloc[-1]) / avg:.1f} × la moyenne 20 h"
               if avg > 0 and math.isfinite(avg) else "volume indisponible")
    return (f"tendance {trend} (prix {last:.6g}, EMA 50 {float(e50.iloc[-1]):.6g}) · "
            f"RSI 14 {r:.0f} · volatilité ATR 14 {a / last * 100:.2f} % du prix · {vol_txt}")


def build_facts(engine, title: str, platform: str, markets: list[str], cause: str,
                next_step: str) -> str:
    """Version calculée de l'analyse (toujours disponible, même sans IA)."""
    lines = [f"ÉVÉNEMENT : {title}", f"Cause : {cause}"]
    broker = engine.brokers.get(platform)
    value = engine.equity.get(platform)
    start = None
    if engine.journal is not None:
        try:
            start = engine.journal.first_equity(platform)
        except Exception:  # noqa: BLE001 - journal en panne : simplement omis
            start = None
    if value is not None:
        if start:
            diff = value - start
            lines.append(f"Capital {platform} : {value:.2f} (départ {start:.2f}, "
                         f"{diff:+.2f} $ soit {diff / start * 100:+.2f} %)")
        else:
            lines.append(f"Capital {platform} : {value:.2f}")
    try:
        lines.append(f"Baisse depuis le plus haut : {engine.breakers.drawdown_pct(platform):.1f} %")
    except Exception as exc:  # noqa: BLE001 - jamais bloquant pour l alerte
        lines.append(f"Baisse depuis le plus haut : indisponible ({type(exc).__name__})")
    for symbol in markets[:3]:
        if broker is None:
            break
        try:
            bid, ask = broker.quote(symbol)
            df = broker.candles(symbol, limit=120)
            lines.append(f"{symbol} : prix {bid:.6g} / {ask:.6g} — {indicators(df)}")
        except Exception as exc:  # noqa: BLE001 - un marché illisible n'empêche pas l'alerte
            lines.append(f"{symbol} : données indisponibles ({type(exc).__name__})")
        if engine.journal is not None:
            try:
                recent = engine.journal.recent_decisions(symbol, 3)
            except Exception:  # noqa: BLE001
                recent = []
            if recent:
                lines.append(f"Dernières décisions {symbol} : " + " ; ".join(
                    f"{d['advisor']} {'bloque' if d['blocked'] else 'accepte'}"
                    + (f" ({d['reason'][:80]})" if d["reason"] else "") for d in recent))
    rows = engine.open_positions()
    if rows:
        lines.append("Positions ouvertes : " + " ; ".join(
            f"{r['market']} {r['side']} {r['qty']:g} entrée {r['entry']:.6g} stop {r['stop']:.6g}"
            for r in rows))
    else:
        lines.append("Positions ouvertes : aucune")
    causes = engine.pause_causes()
    lines.append("Pause : " + ("oui — " + " ; ".join(
        f"{c['origin']} ({c['cible']})" for c in causes) if causes else "non"))
    lines.append(f"Suite : {next_step}")
    lines.append(COMMANDS)
    return "\n".join(lines)


def report(engine, title: str, platform: str, markets: list[str], cause: str, next_step: str,
           writer: Callable[[str], str | None] | None = None) -> str:
    """Analyse finale : rédigée par Claude si disponible, sinon la version calculée."""
    facts = build_facts(engine, title, platform, markets, cause, next_step)
    if writer is not None:
        try:
            text = writer(facts)
        except Exception:  # noqa: BLE001 - IA indisponible : version calculée
            text = None
        if text:
            return f"ÉVÉNEMENT : {title}\n{text}\n{COMMANDS}"
    return facts
