import numpy as np
import pandas as pd

from recherche.modele_flux import donnees

J = donnees.J


def bougies(n):
    rng = np.random.default_rng(1)
    v = rng.uniform(100, 200, n)
    return pd.DataFrame({"ts": np.arange(n) * J, "volume": v, "trades": rng.integers(10, 50, n),
                         "achats": v * rng.uniform(0.3, 0.7, n)})


def test_flux_sans_donnee_future():
    d = bougies(100)
    pd.testing.assert_frame_equal(donnees.flux(d.iloc[:80]), donnees.flux(d).iloc[:80])


def test_humeur_datee_de_la_veille():
    h = pd.DataFrame({"peur": np.arange(50.0), "stables": 100 + np.arange(50.0)},
                     index=np.arange(50) * J)
    modifie = h.copy()
    modifie.loc[40 * J:] = 999.0
    assert donnees.humeur_a(h, 40 * J) == donnees.humeur_a(modifie, 40 * J)
    assert donnees.humeur_a(h, 40 * J)["peur"] == 39


def test_positions_de_la_veille(monkeypatch):
    lus = []
    monkeypatch.setattr(donnees, "lire_metrique", lambda s, j: lus.append(j) or {})
    assert donnees.positions("X", 100 * J) == {}
    assert max(lus) == 99 * J
