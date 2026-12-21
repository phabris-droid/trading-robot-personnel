import numpy as np
import pytest

from research import stats


def test_trades_necessaires_valeur_connue():
    # (1,645 + 0,8416)^2 = 6,18 : pour un écart-type de 1 R et un gain de 1 R, 7 trades
    assert stats.trades_necessaires(1.0, 1.0) == 7
    # un effet 10 fois plus petit demande 100 fois plus de trades
    assert stats.trades_necessaires(1.0, 0.1) == pytest.approx(618, abs=2)


def test_p_corrigee_et_seuil():
    assert stats.p_corrigee(0.05, 1) == pytest.approx(0.05)
    assert stats.p_corrigee(0.05, 20) == pytest.approx(1 - 0.95 ** 20)
    assert stats.p_corrigee(0.31, 81) > 0.999            # essais multiples : rien à conclure
    assert stats.seuil_corrige(0.05, 1) == pytest.approx(0.05)
    assert stats.seuil_corrige(0.05, 81) < 0.001
    with pytest.raises(ValueError):
        stats.p_corrigee(0.05, 0)


def test_intervalle_et_erreur_type():
    r = [1.0, -1.0] * 50
    bas, haut = stats.intervalle_confiance(r)
    assert bas < 0 < haut
    assert stats.erreur_type(r) == pytest.approx(np.std(r, ddof=1) / 10)
    assert stats.stat_t(r) == pytest.approx(0.0)


def test_chance_bootstrap():
    assert stats.chance_bootstrap([1.0] * 50 + [0.9] * 50) < 0.01      # gain net : pas du hasard
    assert 0.3 < stats.chance_bootstrap([1.0, -1.0] * 50) < 0.7        # espérance nulle : hasard


def test_chance_par_blocs():
    assert stats.chance_par_blocs([1.0] * 40, [i % 8 for i in range(40)]) == 0.0
    # blocs de signes opposés : l'espérance est nulle, le hasard est plausible
    mixte = stats.chance_par_blocs([1.0, -1.0] * 20, [i % 10 for i in range(40)])
    assert 0.3 < mixte < 0.8


def test_dependance_aux_meilleurs_trades():
    assert stats.sans_les_meilleurs([1, 2, 3, 100], 1) == pytest.approx(2.0)
    assert stats.part_des_meilleurs([1, 1, 1, 7], 1) == pytest.approx(0.7)


def test_sharpe_degonfle_penalise_le_nombre_d_essais():
    r = np.random.default_rng(3).normal(0.15, 1.0, 400)
    sr, peu, p_peu = stats.sharpe_degonfle(r, 2)
    _, beaucoup, p_beaucoup = stats.sharpe_degonfle(r, 100)
    assert sr > 0 and beaucoup > peu and p_beaucoup < p_peu
    with pytest.raises(ValueError):
        stats.sharpe_degonfle(r, 1)
