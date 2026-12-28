"""Mesure en multiples de R, suspension d'une stratégie et messages associés (CDC V3 §5, §6, §8).

R = résultat net / risque de départ (distance entrée-stop × quantité). Une suspension ne fait
que BLOQUER les entrées : les positions ouvertes restent gérées.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

PIPELINE_PATH = "data/pipeline.json"
SUSPENSIONS_KEY = "suspensions"
EXPECTANCY_TRADES = 30


def load_pipeline(path: str | Path = PIPELINE_PATH) -> dict[tuple[str, str], dict]:
    """Rapports de validation V3 par (marché, stratégie) ; vide si absent ou illisible."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
        return {(r["marche"], r["strategie"]): r for r in rows}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def drawdown_r(results: list[float]) -> float:
    """Baisse actuelle (en R) depuis le plus haut cumulé, trades dans l'ordre."""
    total = peak = 0.0
    for r in results:
        total += r
        peak = max(peak, total)
    return peak - total


def summary(results: list[float]) -> dict:
    """Espérance et intervalle à 95 %, SQN de Tharp, réussite, baisse, pertes de suite."""
    n = len(results)
    if n == 0:
        return {"trades": 0}
    mean = sum(results) / n
    std = math.sqrt(sum((r - mean) ** 2 for r in results) / (n - 1)) if n > 1 else 0.0
    half = 1.96 * std / math.sqrt(n)
    streak = worst = 0
    for r in results:
        streak = streak + 1 if r < 0 else 0
        worst = max(worst, streak)
    return {"trades": n, "esperance_r": round(mean, 3),
            "intervalle_95": [round(mean - half, 3), round(mean + half, 3)],
            "sqn": round(mean / std * math.sqrt(min(n, 100)), 2) if std else None,
            "reussite_pct": round(100 * sum(r > 0 for r in results) / n),
            "baisse_r": round(drawdown_r(results), 2), "pertes_de_suite": worst}


def breach(results: list[float], envelope: dict | None, max_drawdown: float) -> str:
    """Raison de suspendre, ou chaîne vide. `envelope` = Monte Carlo de la validation ; la
    limite fixe `max_drawdown` (en R) n'est jamais assouplie par lui."""
    limit = max_drawdown
    if envelope and envelope.get("baisse_max_p95_r"):
        limit = min(limit, float(envelope["baisse_max_p95_r"]))
    down = drawdown_r(results)
    if down > limit:
        return f"baisse de {down:.1f} R > {limit:.1f} R autorisés"
    if envelope and "esperance_30_p05_r" in envelope and len(results) >= EXPECTANCY_TRADES:
        recent = sum(results[-EXPECTANCY_TRADES:]) / EXPECTANCY_TRADES
        floor = float(envelope["esperance_30_p05_r"])
        if recent < floor:
            return f"espérance des {EXPECTANCY_TRADES} derniers trades {recent:.2f} R < {floor:.2f} R"
    return ""


def by_strategy(rows: list[dict]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for row in rows:
        out.setdefault(row["strategy"], []).append(float(row["r_multiple"]))
    return out
