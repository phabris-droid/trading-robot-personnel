import numpy as np
import pandas as pd
import pytest

from research import simulation as sim


def _serie(n=760, graine=3):
    """Marche aléatoire horaire avec tendance : de quoi produire quelques signaux de cassure."""
    rng = np.random.default_rng(graine)
    close = 100 + np.cumsum(rng.normal(0.03, 0.8, n))
    open_ = np.r_[close[0], close[:-1]]
    haut = np.maximum(open_, close) + rng.uniform(0.05, 0.5, n)
    bas = np.minimum(open_, close) - rng.uniform(0.05, 0.5, n)
    ts = 1_600_000_000 + 3600 * np.arange(n)
    return pd.DataFrame({"ts": ts, "close_ts": ts + 3600, "open": open_, "high": haut, "low": bas,
                         "close": close, "volume": rng.uniform(100, 200, n)})


def test_signaux_sont_coherents(reglages):
    sorties, fin = sim.signaux((0, "breakout"), df=_serie())
    assert sorties, "la série de test doit produire au moins un signal"
    for g in sorties:
        assert g["stop"] < g["entry"] < g["target"] if g["side"] == "buy" else g["target"] < g["entry"] < g["stop"]
        assert g["exit_ts"] >= g["ts"]
    assert fin == int(_serie()["ts"].iloc[-1])


def test_signaux_ne_regardent_pas_vers_l_avenir(reglages):
    """Les signaux d'une série coupée sont ceux de la série complète, pour les mêmes bougies."""
    complet, court = _serie(), _serie().iloc[:600].reset_index(drop=True)
    limite = int(court["close_ts"].iloc[-2])
    a = {(g["ts"], g["side"], round(g["entry"], 6), round(g["stop"], 6), round(g["target"], 6))
         for g in sim.signaux((0, "breakout"), df=complet)[0] if g["ts"] <= limite}
    b = {(g["ts"], g["side"], round(g["entry"], 6), round(g["stop"], 6), round(g["target"], 6))
         for g in sim.signaux((0, "breakout"), df=court)[0] if g["ts"] <= limite}
    assert a == b and a


def _signal(ts, marche="BTCUSDT", unit=4.0):
    return {"market": marche, "platform": "binance", "strategy": "breakout", "side": "buy", "ts": ts,
            "exit_ts": ts + 7200, "ouverte": False, "entry": 100.0, "stop": 98.0, "target": 104.0,
            "unit": unit, "r": unit / 2.0, "refus": []}


def test_simuler_comptabilise_le_gain(reglages):
    t0 = 1_700_000_000
    equity, clos, _ = sim.simuler([_signal(t0)], t0 - 1, t0 + 100_000, reglages)
    assert len(clos) == 1
    assert clos[0]["pnl"] == pytest.approx(clos[0]["unit"] * clos[0]["qty"])
    assert equity["binance"] == pytest.approx(100.0 + clos[0]["pnl"])
    assert equity["capital"] == 100.0


def test_une_seule_position_par_marche(reglages):
    t0 = 1_700_000_000
    signaux = [_signal(t0), _signal(t0 + 1800), _signal(t0 + 1800, marche="ETHUSDT")]
    _, clos, _ = sim.simuler(signaux, t0 - 1, t0 + 100_000, reglages)
    assert sorted(t["market"] for t in clos) == ["BTCUSDT", "ETHUSDT"]


def test_simuler_ignore_ce_qui_est_hors_de_la_periode(reglages):
    t0 = 1_700_000_000
    equity, clos, _ = sim.simuler([_signal(t0 - 500), _signal(t0 + 10 ** 6)], t0, t0 + 1000, reglages)
    assert clos == [] and equity == {"binance": 100.0, "capital": 100.0}
