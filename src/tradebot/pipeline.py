"""Validation anti-surapprentissage (CDC V3 §4) : un couple marché-stratégie n'est « admissible »
que s'il passe toutes les étapes.

1. au moins 5 ans de bougies 1 h ; 2. les 25 % les plus récents sont SCELLÉS ; 3. fenêtres de
6 mois ; 4. paramètres décalés de ±20 % ; 5. coûts doublés ; 6. tests statistiques (espérance,
t, Sharpe déflaté, permutation) ; 7. ouverture des données scellées, une seule fois.
L'évaluation s'arrête au premier échec. Chaque essai est inscrit au registre.

Verdicts : « REJETE », « A_SURVEILLER » (tout passe sauf le nombre de trades : démo seulement),
« ADMISSIBLE ».
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

from tradebot import stats
from tradebot.backtest import BtResult, run_backtest

SEALED_SHARE = 0.25
MIN_YEARS = 5.0
WINDOW_S = 182.625 * 86_400          # 6 mois
MIN_WINDOW_SHARE = 0.60
SHIFTS = (0.8, 1.2)
MIN_PLATEAU_SHARE = 0.5
MIN_EXPECTANCY_R = 0.10
MIN_T = 2.0
MIN_MARKET_TRADES = 30
MIN_STRATEGY_TRADES = 100
PERMUTATIONS = 100
PERMUTATION_SHARE = 0.95
MONTE_CARLO_DRAWS = 10_000
EQUITY = 10_000.0                    # assez grand pour que la taille minimale ne joue pas
# paramètres qui ne sont pas des réglages à décaler (bornes fixes de l'indicateur)
_FIXED = {"atr_period"}


@dataclass
class Report:
    market: str
    strategy: str
    verdict: str = "REJETE"
    failed: str = ""                                  # étape qui a échoué
    measures: dict = field(default_factory=dict)
    monte_carlo: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"marche": self.market, "strategie": self.strategy, "verdict": self.verdict,
                "echec": self.failed, "mesures": self.measures, "monte_carlo": self.monte_carlo}


def r_multiples(result: BtResult) -> np.ndarray:
    return np.array([t.r for t in result.trades], dtype=float)


def t_statistic(r: np.ndarray) -> float:
    if len(r) < 2 or r.std(ddof=1) == 0:
        return 0.0
    return float(r.mean() / r.std(ddof=1) * math.sqrt(len(r)))


def deflated_sharpe(r: np.ndarray, trials: int) -> float:
    """Sharpe par trade moins le Sharpe attendu du MEILLEUR de `trials` essais sans avantage
    (Bailey et López de Prado), exprimé en probabilité : > 0,5 = Sharpe déflaté positif."""
    n = len(r)
    if n < 3 or r.std(ddof=1) == 0:
        return 0.0
    sr = float(r.mean() / r.std(ddof=1))
    z = NormalDist()
    expected = 0.0
    if trials > 1:
        gamma = 0.5772156649
        expected = math.sqrt(1 / (n - 1)) * (
            (1 - gamma) * z.inv_cdf(1 - 1 / trials)
            + gamma * z.inv_cdf(1 - 1 / (trials * math.e)))
    x = (r - r.mean()) / r.std()
    skew, kurt = float((x ** 3).mean()), float((x ** 4).mean())
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr * sr
    if denom <= 0:
        return 0.0
    return z.cdf((sr - expected) * math.sqrt(n - 1) / math.sqrt(denom))


def windows(result: BtResult, start: float, end: float) -> list[list[float]]:
    """R des trades par fenêtre de 6 mois (date d'entrée)."""
    out, a = [], start
    while a + WINDOW_S / 2 < end:
        out.append([t.r for t in result.trades if a <= t.entry_ts < a + WINDOW_S])
        a += WINDOW_S
    return out


def monte_carlo(r: np.ndarray, seed: int = 1) -> dict:
    """Rééchantillonne la suite des trades : baisse maximale (95e percentile, en R), plus longue
    série de pertes et fourchette d'espérance sur 30 trades."""
    if len(r) == 0:
        return {}
    rng = np.random.default_rng(seed)
    paths = rng.choice(r, (MONTE_CARLO_DRAWS, len(r)))
    equity = paths.cumsum(axis=1)
    peaks = np.maximum.accumulate(np.maximum(equity, 0), axis=1)
    drawdown = (peaks - equity).max(axis=1)
    run = np.zeros(MONTE_CARLO_DRAWS)
    worst = np.zeros(MONTE_CARLO_DRAWS)
    for column in (paths < 0).T:
        run = (run + 1) * column
        worst = np.maximum(worst, run)
    thirty = rng.choice(r, (MONTE_CARLO_DRAWS, 30)).mean(axis=1)
    return {"baisse_max_p95_r": round(float(np.percentile(drawdown, 95)), 1),
            "pertes_de_suite_p95": int(np.percentile(worst, 95)),
            "esperance_30_p05_r": round(float(np.percentile(thirty, 5)), 3),
            "esperance_30_p95_r": round(float(np.percentile(thirty, 95)), 3)}


def shuffled(df: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Mêmes bougies (forme et variation) dans un ordre tiré au sort : plus aucune structure."""
    prev = df["close"].shift(1).fillna(df["open"])
    rel = df[["open", "high", "low", "close"]].div(prev, axis=0).to_numpy()
    order = rng.permutation(len(df))
    rel = rel[order]
    close = df["open"].iloc[0] * np.cumprod(rel[:, 3])
    before = np.r_[df["open"].iloc[0], close[:-1]]
    out = df[["ts", "close_ts"]].copy()
    for k, name in enumerate(("open", "high", "low", "close")):
        out[name] = before * rel[:, k]
    out["volume"] = df["volume"].to_numpy()[order]
    return out[["ts", "close_ts", "open", "high", "low", "close", "volume"]]


def shifted_settings(settings, strategy: str, name: str, factor: float):
    """Réglages avec UN paramètre de la stratégie décalé ; None si le décalage est sans objet."""
    cfg = getattr(settings.strategies, strategy)
    value = getattr(cfg, name)
    new = max(2, round(value * factor)) if isinstance(value, int) else value * factor
    if new == value:
        return None
    strategies = settings.strategies.model_copy(
        update={strategy: cfg.model_copy(update={name: new})})
    return settings.model_copy(update={"strategies": strategies})


def doubled_costs(settings, platform: str):
    c = settings.costs.of(platform)
    double = c.model_copy(update={k: getattr(c, k) * 2 for k in type(c).model_fields})
    return settings.model_copy(update={"costs": settings.costs.model_copy(
        update={platform: double})})


def split_sealed(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    cut = int(len(df) * (1 - SEALED_SHARE))
    return df.iloc[:cut].reset_index(drop=True), cut


def evaluate(df: pd.DataFrame, market, settings, trials: int,
             max_drawdown_r: float | None = None) -> Report:
    """Étapes 1 à 7 pour UN couple ; le nombre de trades de la stratégie (tous marchés) est
    vérifié ensuite par `finalize`."""
    rep = Report(market.symbol, market.strategy)
    m = rep.measures

    def fail(step: str) -> Report:
        rep.failed = step
        return rep

    years = (df["close_ts"].iloc[-1] - df["ts"].iloc[0]) / (365.25 * 86_400) if len(df) else 0.0
    m["annees"] = round(float(years), 1)
    if years < MIN_YEARS - 0.05:
        return fail("1. moins de 5 ans d'historique")
    seen, cut = split_sealed(df)                                  # étape 2
    base = run_backtest(seen, market, settings, start_equity=EQUITY)
    r = r_multiples(base)
    m["trades"] = len(r)
    if len(r) < MIN_MARKET_TRADES:
        return fail(f"6. moins de {MIN_MARKET_TRADES} trades")
    m["esperance_r"] = round(float(r.mean()), 3)
    m["pf"] = round(float(min(stats.profit_factor(list(r)), 99.0)), 2)
    wins = windows(base, float(seen["ts"].iloc[0]), float(seen["ts"].iloc[-1]))
    positive = sum(1 for w in wins if w and sum(w) > 0)
    m["fenetres_positives"] = f"{positive}/{len(wins)}"
    if not wins or positive / len(wins) < MIN_WINDOW_SHARE:
        return fail("3. moins de 60 % de fenêtres de 6 mois gagnantes")
    if max_drawdown_r is not None:
        worst = max(float((np.maximum.accumulate(np.maximum(np.cumsum(w), 0)) - np.cumsum(w)).max())
                    for w in wins if w)
        m["pire_baisse_fenetre_r"] = round(worst, 1)
        if worst > max_drawdown_r:
            return fail("3. une fenêtre dépasse la baisse maximale autorisée")
    if m["esperance_r"] < MIN_EXPECTANCY_R or t_statistic(r) < MIN_T:
        m["t"] = round(t_statistic(r), 2)
        return fail("6. espérance < 0,10 R ou t < 2")
    m["t"] = round(t_statistic(r), 2)
    m["sharpe_deflate"] = round(deflated_sharpe(r, trials), 3)
    if m["sharpe_deflate"] <= 0.5:
        return fail("6. Sharpe déflaté négatif (le hasard des essais suffit à l'expliquer)")

    grid = []                                                     # étape 4
    for name in type(getattr(settings.strategies, market.strategy)).model_fields:
        for factor in SHIFTS:
            other = None if name in _FIXED else shifted_settings(settings, market.strategy,
                                                                 name, factor)
            if other is not None:
                grid.append(run_backtest(seen, market, other, start_equity=EQUITY).pnl > 0)
    m["grille_positive"] = f"{sum(grid)}/{len(grid)}"
    if not grid or sum(grid) / len(grid) <= MIN_PLATEAU_SHARE:
        return fail("4. pas de plateau de paramètres")
    costly = run_backtest(seen, market, doubled_costs(settings, market.platform),
                          start_equity=EQUITY)
    m["r_couts_doubles"] = round(float(r_multiples(costly).sum()), 1)
    if m["r_couts_doubles"] <= 0:
        return fail("5. perdante avec les coûts doublés")

    rng = np.random.default_rng(1)
    total, beaten = float(r.sum()), 0
    for _ in range(PERMUTATIONS):
        other_r = r_multiples(run_backtest(shuffled(seen, rng), market, settings,
                                           start_equity=EQUITY))
        beaten += total > float(other_r.sum())
    m["permutation"] = round(beaten / PERMUTATIONS, 2)
    if m["permutation"] < PERMUTATION_SHARE:
        return fail("6. ne bat pas 95 % des prix mélangés")

    warmup = settings.validation.warmup_candles                   # étape 7 : une seule fois
    tail = df.iloc[max(0, cut - warmup + 1):].reset_index(drop=True)
    sealed = r_multiples(run_backtest(tail, market, settings, start_equity=EQUITY))
    m["scelle_trades"] = len(sealed)
    m["scelle_esperance_r"] = round(float(sealed.mean()), 3) if len(sealed) else 0.0
    if len(sealed) == 0 or sealed.mean() < MIN_EXPECTANCY_R:
        return fail("7. échec sur les données scellées")

    rep.monte_carlo = monte_carlo(np.concatenate([r, sealed]))
    rep.verdict = "ADMISSIBLE"
    return rep


def finalize(reports: list[Report]) -> list[Report]:
    """Étape 6 : au moins 100 trades par stratégie (tous marchés), sinon « à surveiller »."""
    totals: dict[str, int] = {}
    for rep in reports:
        totals[rep.strategy] = totals.get(rep.strategy, 0) + rep.measures.get("trades", 0)
    for rep in reports:
        if rep.verdict == "ADMISSIBLE" and totals[rep.strategy] < MIN_STRATEGY_TRADES:
            rep.verdict = "A_SURVEILLER"
            rep.failed = f"6. moins de {MIN_STRATEGY_TRADES} trades pour la stratégie"
    return reports


# --- registre des essais et verdicts ----------------------------------------------------------

def read_registry(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_registry(path: str | Path, entry: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def trial_key(market: str, strategy: str, params: dict) -> str:
    return f"{market}|{strategy}|{json.dumps(params, sort_keys=True)}"
