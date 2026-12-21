"""Essai à blanc fidèle : exécutions, coupures, refus et comparaison avec le backtest."""
import pandas as pd
import pytest
from tradebot.strategies.base import Signal

from research.essai import __main__ as prog
from research.essai import ecarts, moteur

J = moteur.JOUR
T0 = 20_000 * J


def _jours(n=320, ouverture=100.0):
    """n bougies closes puis la bougie en cours, prix plat à 100."""
    ts = [T0 + J * (i - n) for i in range(n + 1)]
    return pd.DataFrame({"ts": ts, "close_ts": [t + J for t in ts], "open": [ouverture] * (n + 1),
                         "high": 101.0, "low": 99.0, "close": 100.0, "volume": 10.0})


def _minutes(*bougies):
    return pd.DataFrame([{"ts": T0 + 60 * i, "close_ts": T0 + 60 * (i + 1), "open": o, "high": h,
                          "low": low, "close": o, "volume": 1.0}
                         for i, (o, h, low) in enumerate(bougies)], columns=prog.COLONNES)


@pytest.fixture
def signal(monkeypatch):
    """La cassure signale un achat à chaque clôture : stop 95, objectif 110."""
    monkeypatch.setitem(moteur.REGISTRY, "breakout",
                        lambda df, p, sides, atr_n=14: Signal("buy", 100.0, 95.0, 110.0, "test"))
    monkeypatch.setitem(moteur.EXITS, "breakout", lambda *a: False)


def _ouvrir(s, maintenant=T0 + 30, jours=None):
    etat = moteur.etat_initial(T0 - J)
    etat["vu"]["BTCUSDT"] = T0 - J                      # essai déjà en route la veille
    moteur.pas(etat, s, "BTCUSDT", _jours() if jours is None else jours, _minutes(), maintenant)
    return etat


def test_entree_a_l_ouverture_avec_la_taille_du_robot(reglages, signal):
    etat = _ouvrir(reglages)
    pos = etat["positions"]["BTCUSDT"]
    assert pos["entree"] == pytest.approx(100.0 * (1 + 0.01 / 200))
    valeur = pos["qty"] * pos["entree"]
    assert valeur <= 25.0 + 1e-6                        # plafond de 25 % du capital
    assert pos["qty"] * (pos["entree"] - pos["stop"]) <= 1.0 + 1e-6      # au plus 1 % risqué


def test_signal_vu_trop_tard_est_refuse_comme_par_le_robot(reglages, signal):
    etat = _ouvrir(reglages, maintenant=T0 + 3600)
    assert etat["positions"] == {} and "périmé" in etat["refus"][0]["raison"]


def test_premier_passage_ne_trade_pas_un_signal_anterieur(reglages, signal):
    etat = moteur.etat_initial(T0 + 30)
    moteur.pas(etat, reglages, "BTCUSDT", _jours(), _minutes(), T0 + 30)
    assert etat["positions"] == {} and etat["refus"] == []


def test_la_meme_bougie_n_est_decidee_qu_une_fois(reglages, signal):
    etat = _ouvrir(reglages)
    moteur.pas(etat, reglages, "BTCUSDT", _jours(), _minutes((100, 111, 99.5)), T0 + 120)
    moteur.pas(etat, reglages, "BTCUSDT", _jours(), _minutes(), T0 + 180)
    assert len(etat["fermees"]) == 1 and etat["positions"] == {}
    assert etat["fermees"][0]["motif"] == "objectif"


def test_stop_touche_pendant_une_coupure_avec_trou_de_prix(reglages, signal):
    """Le prix saute sous le stop puis remonte avant le redémarrage : la perte est comptée."""
    etat = _ouvrir(reglages)
    moteur.pas(etat, reglages, "BTCUSDT", _jours(), _minutes((100, 101, 99), (90, 100, 89),
                                                             (100, 101, 99)), T0 + 7200)
    [t] = etat["fermees"]
    assert t["motif"] == "stop" and t["sortie"] == pytest.approx(90 * 0.9995 * (1 - 0.01 / 200))
    assert t["r"] < -1.5 and etat["solde"] < 100.0


def test_sortie_de_la_strategie_a_l_ouverture_suivante(reglages, signal, monkeypatch):
    etat = _ouvrir(reglages)
    monkeypatch.setitem(moteur.EXITS, "breakout", lambda *a: True)
    monkeypatch.setitem(moteur.REGISTRY, "breakout", lambda *a: None)
    demain = _jours()
    suite = demain.iloc[[-1]].assign(ts=T0 + J, close_ts=T0 + 2 * J, open=104.0)
    moteur.pas(etat, reglages, "BTCUSDT", pd.concat([demain, suite], ignore_index=True),
               _minutes(), T0 + J + 30)
    [t] = etat["fermees"]
    assert t["motif"] == "sortie de la stratégie"
    assert t["sortie"] == pytest.approx(104 * (1 - 0.01 / 200)) and t["sortie_ts"] == T0 + J


def test_comparaison_avec_le_backtest():
    etat = moteur.etat_initial(T0)
    etat["fermees"] = [{"marche": "BTCUSDT", "signal_ts": T0, "entree": 100.0, "sortie": 110.0,
                        "r": 1.9}]
    etat["refus"] = [{"marche": "BTCUSDT", "signal_ts": T0 + 5 * J, "raison": "signal périmé"}]
    attendus = [{"ts": T0, "entry": 100.0, "unit": 9.5, "r": 1.9, "ouverte": False},
                {"ts": T0 + 5 * J, "entry": 100.0, "unit": -5.0, "r": -1.0, "ouverte": False}]
    a, b = ecarts.comparer(etat, "BTCUSDT", attendus)
    assert a["statut"] == "identique"
    assert b["statut"] == "manqué par l'essai" and b["raison"] == "signal périmé"
    attendus[0]["r"] = -1.0
    assert ecarts.comparer(etat, "BTCUSDT", attendus)[0]["statut"] == "écart"


def test_le_backtest_voit_le_meme_trade_que_l_essai(reglages, signal, monkeypatch):
    monkeypatch.setitem(ecarts.sim.REGISTRY, "breakout", moteur.REGISTRY["breakout"])
    jours = _jours()
    [t] = ecarts.backtest(reglages, "BTCUSDT", jours, T0 - 1)
    etat = _ouvrir(reglages, jours=jours)
    assert t["ts"] == etat["positions"]["BTCUSDT"]["signal_ts"]
    assert t["entry"] == pytest.approx(etat["positions"]["BTCUSDT"]["entree"])


def test_une_panne_est_journalisee_et_n_arrete_pas_les_autres(reglages, caplog):
    class Http:
        def get(self, url, params, timeout):
            raise RuntimeError("réseau coupé")

    erreurs = prog.tour(moteur.etat_initial(T0), reglages, Http(), {}, T0)
    assert erreurs == list(moteur.MARCHES) and "réseau coupé" in caplog.text


def test_l_essai_ne_lit_ni_env_ni_cle():
    source = "".join(p.read_text(encoding="utf-8") for p in prog.Path(prog.__file__).parent.glob("*.py"))
    assert "load_env(" not in source and "API_KEY" not in source and "from_settings" not in source


def test_les_minutes_entre_l_ouverture_et_l_achat_sont_verifiees(reglages, signal, monkeypatch):
    def pas(etat, s, marche, jours, minutes, maintenant):
        etat["positions"][marche] = {"entree_ts": float(T0)}

    monkeypatch.setattr(prog.moteur, "pas", pas)
    monkeypatch.setattr(prog, "bougies", lambda *a, **k: _jours())
    etat = moteur.etat_initial(T0 - J)
    assert prog.tour(etat, reglages, None, {}, T0 + 600) == []
    assert etat["verifie"]["BTCUSDT"] == T0


def test_stop_suiveur_comme_le_robot_sans_rejuger_les_minutes_passees(reglages, signal, monkeypatch):
    """Clôture à +1,6 R : le stop monte à meilleur - 1 R. Les minutes d'avant la clôture, sous le
    NOUVEAU stop, ne doivent pas déclencher ; le R reste calculé sur le stop initial."""
    etat = _ouvrir(reglages)
    monkeypatch.setitem(moteur.REGISTRY, "breakout", lambda *a: None)
    jours = _jours()
    suite = jours.iloc[[-1]].assign(ts=T0 + J, close_ts=T0 + 2 * J, open=108.0)
    demain = pd.concat([jours, suite], ignore_index=True)
    demain.loc[demain["ts"] == T0, ["open", "high", "low", "close"]] = [100.0, 108.5, 99.0, 108.0]
    moteur.pas(etat, reglages, "BTCUSDT", demain, _minutes((100, 101, 99)), T0 + J + 30)
    pos = etat["positions"]["BTCUSDT"]
    assert pos["stop"] == pytest.approx(108.0 - (pos["entree"] - 95.0))
    assert pos["stop_initial"] == 95.0 and etat["fermees"] == []
    moteur.surveiller(etat, reglages, "BTCUSDT", _minutes((100, 101, 99)).assign(ts=T0 + J + 60))
    [t] = etat["fermees"]                               # ouverture sous le stop relevé : trou
    assert t["r"] == pytest.approx((t["sortie"] - t["entree"] - (t["entree"] + t["sortie"]) * 0.001)
                                   / (t["entree"] - 95.0))
