"""Tests du modèle v4 : aucune fuite de données futures, purge de la validation croisée, taille."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DOSSIER = Path(__file__).parents[1] / "modele-v4"
sys.path.insert(0, str(DOSSIER))


def charger(nom):
    spec = importlib.util.spec_from_file_location(nom, DOSSIER / f"{nom}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[nom] = mod
    spec.loader.exec_module(mod)
    return mod


variables = charger("variables")
entrainer = charger("entrainer")
J = 86_400
T = 400 * J                       # instant de décision (00:00 UTC), 400 jours après l'origine


def jours(n, debut=0):
    return [debut + i * J for i in range(n)]


def donnees(futur: float, retard=1):
    """Séries synthétiques ; `futur` remplace TOUTES les valeurs que l'on ne doit pas connaître."""
    def serie(f):
        idx = jours(430)
        return pd.Series([f(t) for t in idx], index=idx, dtype=float)
    fin = pd.Series([0.0003 if t < T else futur for t in range(0, 430 * J, 8 * 3600 if False else 28800)],
                    index=range(0, 430 * J, 28800), dtype=float)
    perp = serie(lambda t: 100.0 if t < T else futur)
    oi = serie(lambda t: 1000 + t / J if t < T else futur)
    met = pd.DataFrame({"oi": oi, "preneurs": serie(lambda t: 1.0 if t < T else futur)})
    # on-chain : la valeur du jour D (= T - J) ne doit pas être lue, seulement D-1 et avant
    onc = {m: {"btc": serie(lambda t: 2.0 + t / (400 * J) if t <= T - 2 * J else futur)}
           for m in ("CapMVRVCur", "AdrActCnt", "FlowInExNtv", "FlowOutExNtv", "SplyExNtv")}
    onc["CapMVRVCur"]["x"] = onc["CapMVRVCur"]["btc"]
    onc["AdrActCnt"]["x"] = onc["AdrActCnt"]["btc"]
    return variables.Donnees({"XUSDT": fin}, {"XUSDT": perp}, {"XUSDT": met}, onc, retard)


def test_aucune_variable_ne_lit_le_futur():
    spot = pd.Series(100.0, index=jours(430))
    btc = pd.Series(np.linspace(1, 2, 430), index=jours(430))
    tech = dict.fromkeys(("atr_sur_cloture", "atr_sur_moyenne", "tendance_200j", "force_cassure"), 1.0)
    a = variables.toutes(donnees(1.0), "XUSDT", T, spot, tech, btc, ["XUSDT"] * 3)
    b = variables.toutes(donnees(9999.0), "XUSDT", T, spot, tech, btc, ["XUSDT"] * 3)
    assert a == b or all((x == y) or (x != x and y != y) for x, y in zip(a.values(), b.values(), strict=True))
    assert not np.isnan(a["mvrv_crypto"]) and not np.isnan(a["oi_var_7j"])


def test_le_onchain_du_jour_de_decision_n_est_pas_lu():
    d = donnees(1.0)
    valeur = d.mvrv("x", T)
    d.onchain["CapMVRVCur"]["x"].loc[T - J] = 12345.0       # jour D : publié après la décision
    assert d.mvrv("x", T) == valeur
    d3 = donnees(1.0, retard=3)
    d3.onchain["CapMVRVCur"]["x"].loc[T - 3 * J] = 12345.0  # avec 2 jours de plus, D-2 est aussi caché
    assert d3.mvrv("x", T) != np.log(12345.0)


def test_financement_strictement_avant_la_decision():
    d = donnees(1.0)
    v = d.fin_7j("XUSDT", T)
    d.financement["XUSDT"].loc[T] = 5.0                     # règlement à 00:00 pile : pas connu
    assert d.fin_7j("XUSDT", T) == v


def test_la_purge_retire_ce_qui_touche_le_bloc():
    ts = np.array([i * 5 * J for i in range(40)])
    sortie = ts + 8 * J                                      # chaque trade dure 8 jours
    bloc = np.arange(10, 20)
    tr = entrainer.masque_cv(ts, sortie, bloc)
    assert not tr[bloc].any()
    avant = np.flatnonzero(tr & (ts < ts[bloc].min()))
    assert (sortie[avant] < ts[bloc].min()).all()            # aucun trade d'avant qui déborde
    apres = np.flatnonzero(tr & (ts > ts[bloc].max()))
    assert (ts[apres] > ts[bloc].max() + 10 * J).all()       # embargo de 10 jours


def test_la_taille_ne_depasse_pas_la_marge():
    p = np.array([0.9, 0.9, 0.2])
    b = np.array([0.5, 0.5, 0.5])
    valeur1 = np.array([30.0, 100.0, 30.0])                  # valeur d'une position à 1 $ de risque
    m = entrainer.multiplicateurs(p, b, valeur1, "B")
    assert m[0] == 50 / 30 or m[0] == 1.5                    # coupée à 1,5 (borne) ou à la marge
    assert m[1] == 1.0                                       # déjà au-delà de la marge : pas d'augmentation
    assert m[2] == 0.5                                       # borne basse
    assert (entrainer.multiplicateurs(p, b, valeur1, "A") == 1).all()
