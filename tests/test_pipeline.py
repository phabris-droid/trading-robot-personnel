"""Validation anti-surapprentissage (CDC V3 §4 et §9 : une stratégie au hasard doit être
rejetée)."""
import numpy as np
import pandas as pd
import pytest

from tradebot import pipeline
from tradebot.settings import load_settings

SETTINGS = load_settings("config/config.yaml", env={})
MARKET = SETTINGS.markets[0]


def _candles(n, seed=3, step=3600):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, n)))
    opened = np.r_[100, close[:-1]]
    ts = 1_600_000_000 + np.arange(n) * step
    return pd.DataFrame({"ts": ts, "close_ts": ts + step, "open": opened,
                         "high": np.maximum(opened, close) * 1.001,
                         "low": np.minimum(opened, close) * 0.999, "close": close,
                         "volume": 1.0})


def test_short_history_is_rejected():
    rep = pipeline.evaluate(_candles(2000), MARKET, SETTINGS, trials=18)
    assert rep.verdict == "REJETE" and rep.failed.startswith("1.")


@pytest.mark.parametrize("seed", [3, 11])
def test_a_random_walk_is_always_rejected(seed):
    # bougies de 4 h pour couvrir 5 ans avec peu de lignes
    rep = pipeline.evaluate(_candles(11_000, seed, step=4 * 3600), MARKET, SETTINGS, trials=18)
    assert rep.verdict == "REJETE"


def test_deflated_sharpe_gets_stricter_with_more_trials():
    r = np.random.default_rng(1).normal(0.15, 1.0, 200)
    assert pipeline.deflated_sharpe(r, 100) < pipeline.deflated_sharpe(r, 1)


def test_monte_carlo_bounds_are_ordered():
    mc = pipeline.monte_carlo(np.array([1.5, -1.0, -1.0, 1.5, -1.0] * 20))
    assert mc["baisse_max_p95_r"] > 0 and mc["pertes_de_suite_p95"] >= 2
    assert mc["esperance_30_p05_r"] < mc["esperance_30_p95_r"]


def test_shuffled_prices_keep_the_same_moves():
    df = _candles(500)
    other = pipeline.shuffled(df, np.random.default_rng(1))
    assert np.isclose(other["close"].iloc[-1], df["close"].iloc[-1])
    assert (other["high"] >= other["low"]).all()


def test_too_few_trades_for_the_strategy_only_watch():
    rep = pipeline.Report("A", "breakout", verdict="ADMISSIBLE", measures={"trades": 40})
    assert pipeline.finalize([rep])[0].verdict == "A_SURVEILLER"


def test_registry_keeps_every_trial(tmp_path):
    path = tmp_path / "registre.jsonl"
    pipeline.append_registry(path, {"cle": "a"})
    pipeline.append_registry(path, {"cle": "b"})
    assert [e["cle"] for e in pipeline.read_registry(path)] == ["a", "b"]
