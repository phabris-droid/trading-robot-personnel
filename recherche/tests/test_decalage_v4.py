import importlib.util
from pathlib import Path

import pandas as pd

spec = importlib.util.spec_from_file_location(
    "decalage", Path(__file__).parents[1] / "modele-v4" / "decalage.py")
decalage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(decalage)

J = decalage.J
SERIE = pd.Series(range(20), index=[i * J for i in range(20)])
T = 10 * J          # décision à la clôture du jour 9


def test_prix_et_interet_ouvert_du_jour_qui_clot():
    assert decalage.disponible(SERIE, T, "prix").iloc[-1] == 9
    assert decalage.disponible(SERIE, T, "metriques").iloc[-1] == 9


def test_onchain_un_jour_de_retard():
    assert decalage.disponible(SERIE, T, "onchain").iloc[-1] == 8


def test_le_futur_ne_change_rien():
    modifie = SERIE.copy()
    modifie.loc[T:] = 999
    for source in decalage.RETARD_JOURS:
        pd.testing.assert_series_equal(decalage.disponible(SERIE, T, source),
                                       decalage.disponible(modifie, T, source))
