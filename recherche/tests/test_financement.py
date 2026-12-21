import numpy as np
import pandas as pd

from recherche.financement import filtre

J = filtre.J
TS = 100 * J


def taux(valeur: float, depuis: int = 93, jusqu: int = 100) -> pd.Series:
    x = np.array([j * J + h * 3600 for j in range(depuis, jusqu) for h in (0, 8, 16)], float)
    return pd.Series(valeur, index=x)


def test_moyenne_par_jour():
    assert np.isclose(filtre.moyen_par_jour(taux(0.0001), TS), 0.0003)


def test_aucune_donnee_future():
    base = taux(0.0001)
    futur = pd.concat([base, pd.Series([9.0, 9.0], index=[TS + 0.001, TS + J])])
    assert filtre.moyen_par_jour(futur, TS) == filtre.moyen_par_jour(base, TS)


def test_moins_de_trois_jours_inconnu():
    assert np.isnan(filtre.moyen_par_jour(taux(0.0001, 98, 100), TS))


def test_variantes():
    donnees = {"BTCUSDT": taux(0.0001), "ETHUSDT": taux(0.0001), "XUSDT": taux(0.001),
               "NUSDT": taux(-0.0001)}
    assert not filtre.garder("V1", TS, "XUSDT", donnees)      # financement extrême
    assert filtre.garder("V1", TS, "NUSDT", donnees)
    assert filtre.garder("V1", TS, "INCONNU", donnees)
    assert filtre.garder("V2", TS, "INCONNU", donnees)        # humeur du marché positive
    assert filtre.garder("V3", TS, "XUSDT", donnees)
    assert not filtre.garder("V3", TS, "NUSDT", donnees)
    assert not filtre.garder("V3", TS, "INCONNU", donnees)
