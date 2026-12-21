import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
from recherche.portage import strategie as st  # noqa: E402

S = ["BTCUSDT", "ETHUSDT"]


def _donnees(taux_jour=0.001, n=40):
    j = pd.date_range("2021-01-04", periods=n)          # un lundi
    spot = pd.DataFrame(100.0, index=j, columns=S)
    taux = pd.DataFrame(taux_jour, index=j, columns=S)
    tete = pd.DataFrame(True, index=j, columns=S)
    return spot, spot.copy(), spot.copy(), taux, tete


def test_neutre_au_prix_et_encaisse_le_financement():
    spot, perp, haut, taux, tete = _donnees()
    spot.iloc[20:] *= 1.3
    perp.iloc[20:] *= 1.3
    haut.iloc[20:] *= 1.3
    w = st.poids("V1", spot, perp, taux, tete)
    assert w.iloc[-1].sum() == pytest.approx(0.5)          # la moitié du capital, l'autre en marge
    r, liq = st.rendements(w, spot, perp, haut, taux, frais_x=0)
    assert liq == 0 and r.iloc[20] == pytest.approx(0.0005) and r.iloc[:8].sum() == 0


def test_financement_negatif_paye_par_le_vendeur_et_filtre():
    spot, perp, haut, taux, tete = _donnees(taux_jour=-0.001)
    assert st.poids("V2", spot, perp, taux, tete).to_numpy().sum() == 0
    w = st.poids("V1", spot, perp, taux, tete)
    assert st.rendements(w, spot, perp, haut, taux, frais_x=0)[0].iloc[-1] < 0


def test_liquidation_sur_une_flambee():
    spot, perp, haut, taux, tete = _donnees(taux_jour=0.0)
    haut.iloc[23, 0] = 200.0
    w = st.poids("V1", spot, perp, taux, tete)
    r, liq = st.rendements(w, spot, perp, haut, taux, frais_x=0)
    assert liq == 1 and r.iloc[23] == pytest.approx(-0.25 * 0.9)


def test_aucun_regard_vers_l_avenir():
    spot, perp, _, taux, tete = _donnees()
    taux = taux * np.linspace(-1, 2, len(taux))[:, None]
    complet = st.poids("V2", spot, perp, taux, tete)
    court = st.poids("V2", spot.iloc[:25], perp.iloc[:25], taux.iloc[:25], tete.iloc[:25])
    assert np.allclose(court, complet.iloc[:25])


def test_le_reequilibrage_hebdomadaire_coute():
    spot, perp, haut, taux, tete = _donnees(taux_jour=0.0)
    w = st.poids("V1", spot, perp, taux, tete)
    plat = st.rendements(w, spot, perp, haut, taux)[0].sum()
    spot.iloc[20:] *= 1.3
    perp.iloc[20:] *= 1.3
    bouge = st.rendements(w, spot, perp, spot, taux)[0].sum()
    assert bouge < plat
