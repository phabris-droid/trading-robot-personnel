"""Dépôts, retraits, transferts Earn : des mouvements de capital, pas du P&L. La mesure juste est
la BAISSE EN POURCENTAGE : un mouvement ne doit ni la créer, ni l'effacer. Les tests « xfail »
montrent ce que le code actuel fait mal ; `strict` : ils signaleront quand ce sera corrigé."""
import pytest

from tradebot.risk.breakers import Breakers
from tradebot.settings import load_settings

RISK = load_settings("config/config.yaml", env={}).risk
T0 = 1_794_218_400.0
AVEC_POSITION, SANS_POSITION = False, True          # valeur de movement_ok donnée par le moteur


@pytest.fixture
def br():
    return Breakers(RISK, clock=lambda: T0)


def lire(br, capital, sans_position=SANS_POSITION, fois=2):
    """Deux lectures : une variation de plus de 10 % est confirmée au cycle suivant."""
    events = []
    for _ in range(fois):
        events += br.update_equity("binance", capital, sans_position)
    return events


def test_transfert_vers_earn_au_plus_haut(br):
    lire(br, 100.0)
    events = lire(br, 20.0)                                  # 80 $ placés en Earn
    assert "plancher" not in events and br.drawdown_pct("binance") == pytest.approx(0.0)


def test_retrait_au_plus_haut(br):
    lire(br, 100.0)
    assert "plancher" not in lire(br, 60.0) and br.can_enter("binance", [], 0) is None


def test_depot_releve_le_plus_haut(br):
    lire(br, 100.0)
    lire(br, 150.0)
    assert br.drawdown_pct("binance") == pytest.approx(0.0)


def test_transfert_vers_earn_pendant_une_baisse_garde_le_meme_pourcentage(br):
    lire(br, 100.0)
    lire(br, 90.0, AVEC_POSITION)                            # vraie baisse de 10 %
    lire(br, 10.0)                                           # 80 $ vers Earn
    assert br.drawdown_pct("binance") == pytest.approx(10.0) and not br.floor_reached("binance")


def test_retour_depuis_earn_n_efface_pas_la_baisse(br):
    lire(br, 100.0)
    lire(br, 90.0, AVEC_POSITION)
    lire(br, 180.0)                                          # 90 $ reviennent d'Earn
    assert br.drawdown_pct("binance") == pytest.approx(10.0)


def test_depot_ne_cache_pas_une_perte_du_jour(br):
    lire(br, 100.0)
    lire(br, 150.0)                                          # dépôt de 50 $
    assert "pause_jour" in lire(br, 144.0, AVEC_POSITION)    # 4 % perdus ensuite


@pytest.mark.xfail(strict=True, reason="position ouverte : le virement est compté comme une perte")
def test_transfert_pendant_une_position_ouverte(br):
    lire(br, 100.0)
    events = lire(br, 60.0, AVEC_POSITION)                   # 40 $ libres partent vers Earn
    assert "plancher" not in events and "pause_jour" not in events


@pytest.mark.xfail(strict=True, reason="ordre incertain : la borne haute compte le virement")
def test_transfert_pendant_un_ordre_incertain(br):
    lire(br, 100.0)
    events = []
    for _ in range(2):                                       # borne = capital lu + ordre incertain
        events += br.check_drawdown_bound("binance", 60.0)
    assert "plancher" not in events
