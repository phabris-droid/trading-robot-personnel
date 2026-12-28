import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
from recherche import final, tendance as t  # noqa: E402


def _prix(n=600):
    g = np.random.default_rng(1)
    jours = pd.bdate_range("2015-01-01", periods=n)
    return pd.DataFrame(100 * np.exp(g.normal(0, 0.01, (n, 3)).cumsum(axis=0)), index=jours,
                        columns=["A", "B", "CUSDT"])


def _app(prix):
    return pd.DataFrame(True, index=prix.index, columns=prix.columns)


@pytest.mark.parametrize("variante", t.VARIANTES)
def test_aucun_regard_vers_l_avenir(variante):
    prix = _prix()
    complet = t.poids(prix, _app(prix), ["CUSDT"], variante)
    court = prix.iloc[:437]
    assert np.allclose(t.poids(court, _app(court), ["CUSDT"], variante), complet.iloc[:437])


def test_crypto_jamais_vendue_et_exposition_bornee():
    prix = _prix()
    for v in t.VARIANTES:
        w = t.poids(prix, _app(prix), ["CUSDT"], v)
        assert (w["CUSDT"] >= 0).all() and w.abs().sum(axis=1).max() <= 3 + 1e-9


def test_le_poids_decide_ne_compte_que_deux_seances_plus_tard():
    prix = _prix(10)
    cible = pd.DataFrame(0.0, index=prix.index, columns=prix.columns)
    cible.iloc[4:, 0] = 1.0
    r, _ = t.rendements(prix, cible, ["CUSDT"], financement=False, frais_x=0)
    assert (r.iloc[:6] == 0).all() and r.iloc[6] == pytest.approx(prix["A"].iloc[6] / prix["A"].iloc[5] - 1)


def test_rejet_si_une_seule_condition_manque():
    bon, ref = {"an": 0.10, "sharpe": 1.0}, {"an": 0.1, "sharpe": 0.5}
    assert all(ok for _, ok in final.verdict(bon, ref, ref))
    assert not all(ok for _, ok in final.verdict({**bon, "an": 0.03}, ref, ref))


def test_cotation_fausse_retiree_mais_vraie_chute_gardee():
    from recherche.donnees import sans_cotations_fausses
    fausse = pd.Series([19.5, 13.0, 19.56, 19.5])
    vraie = pd.Series([19.5, 14.0, 14.2, 14.1])
    assert list(sans_cotations_fausses(fausse)) == [19.5, 19.56, 19.5]
    assert len(sans_cotations_fausses(vraie)) == 4
