import pytest

from research.couts import cout_en_r, doubler


def _trade(platform, heures=0):
    return {"platform": platform, "entry": 100.0, "stop": 98.0, "ts": 0, "exit_ts": heures * 3600,
            "unit": 4.0, "r": 2.0}


def test_cout_binance_en_r(reglages):
    # (2 x 0,1 % de frais + 0,01 % de spread + 0,05 % de glissement) x 100 = 0,26 pour un risque de 2
    assert cout_en_r(_trade("binance"), reglages) == pytest.approx(0.13)


def test_cout_capital_inclut_le_financement(reglages):
    # 24 h de financement : (0 + 0,01 + 0,02 + 0,02) % x 100 = 0,05 pour un risque de 2
    assert cout_en_r(_trade("capital", 24), reglages) == pytest.approx(0.025)
    assert cout_en_r(_trade("capital", 0), reglages) < cout_en_r(_trade("capital", 24), reglages)


def test_doubler_retire_le_cout_une_seconde_fois(reglages):
    g = _trade("binance")
    d = doubler(g, reglages)
    assert d["r"] == pytest.approx(g["r"] - 0.13)
    assert d["unit"] == pytest.approx(g["unit"] - 0.26)
    assert g["r"] == 2.0                           # l'original n'est pas modifié
