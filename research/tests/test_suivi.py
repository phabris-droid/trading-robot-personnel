import pytest

pytest.importorskip("pandas")
from research.experiments import suivi
from research.experiments.univers import EXCLUS


def _t(ts, fin):
    return {"ts": ts, "exit_ts": fin, "r": 1.0}


def test_portefeuille_limite_a_deux_places():
    trades = [_t(1, 10), _t(2, 5), _t(3, 9), _t(6, 20)]
    assert [t["ts"] for t in suivi.prendre(trades)] == [1, 2, 6]


def test_liste_figee_sans_stablecoin():
    assert len(set(suivi.LISTE)) == 16
    assert not [s for s in suivi.LISTE if s.removesuffix("USDT") in EXCLUS]
