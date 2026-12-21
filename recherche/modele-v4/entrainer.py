"""Étape 3 du plan (PLAN.md) : walk-forward 2022-2024, critères 1 à 8. Rien de plus que le plan.

    PYTHONPATH=.;recherche/modele-v4;src;<lib sklearn> python recherche/modele-v4/entrainer.py
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from research import registre, stats
from research.couts import doubler
from research.experiments.controle_desk import drawdown
from research.experiments.suivi import PLACES
from research.experiments.univers import DOSSIER
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tradebot.settings import load_settings

from variables import NOMS

J = 86_400
GRAINE = 20261221
ANNEES_TEST = (2022, 2023, 2024)
EMBARGO = 10 * J
TIRAGES = 10_000
CAPITAL, RISQUE = 100.0, 1.0
COMBOS = {"M1": [{"C": c} for c in (0.01, 0.1, 1.0)],
          "M2": [{"feuille": f, "iter": n} for f in (30, 60) for n in (50, 100, 200)]}
POLITIQUES = ("A", "B")
DOSSIER_R = Path(__file__).resolve().parent / "resultats"


def fabriquer(modele: str, h: dict):
    if modele == "M1":
        return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(),
                             LogisticRegression(C=h["C"], max_iter=5000))
    return HistGradientBoostingClassifier(max_depth=2, learning_rate=0.03, max_iter=h["iter"],
                                          min_samples_leaf=h["feuille"], l2_regularization=10.0,
                                          random_state=GRAINE)


def masque_cv(ts: np.ndarray, sortie: np.ndarray, bloc: np.ndarray) -> np.ndarray:
    """Entraînement autorisé pour valider le `bloc` : on retire tout trade dont la durée touche le bloc,
    et ceux qui commencent moins de 10 jours après lui (purge + embargo)."""
    t0, t1 = ts[bloc].min(), ts[bloc].max()
    dedans = np.zeros(len(ts), bool)
    dedans[bloc] = True
    return ~dedans & ((sortie < t0) | (ts > t1 + EMBARGO))


def perte_cv(X, y, ts, sortie, modele: str, h: dict) -> float:
    pertes = []
    for bloc in np.array_split(np.argsort(ts, kind="stable"), 5):
        tr = masque_cv(ts, sortie, bloc)
        if len(np.unique(y[tr])) < 2 or len(np.unique(y[bloc])) < 2:
            continue
        m = fabriquer(modele, h).fit(X[tr], y[tr])
        pertes.append(log_loss(y[bloc], m.predict_proba(X[bloc])[:, 1], labels=[0, 1]))
    return float(np.mean(pertes)) if pertes else float("inf")


def marche_avant(jeu: pd.DataFrame, modele: str):
    """Pour chaque année de test : choix des réglages par CV purgée sur l'entraînement seulement,
    puis prédictions de test. Rend (probabilités alignées sur `jeu`, journal, modèles)."""
    X, y = jeu[NOMS].to_numpy(float), jeu["etiquette"].to_numpy()
    ts, sortie = jeu["ts"].to_numpy(), jeu["exit_ts"].to_numpy()
    proba = np.full(len(jeu), np.nan)
    base = np.full(len(jeu), np.nan)
    journal, modeles = [], {}
    for an in ANNEES_TEST:
        debut = int(pd.Timestamp(f"{an}-01-01").timestamp())
        tr = sortie < debut - EMBARGO
        te = (jeu["annee"] == an).to_numpy()
        pertes = [perte_cv(X[tr], y[tr], ts[tr], sortie[tr], modele, h) for h in COMBOS[modele]]
        k = int(np.argmin(pertes))
        m = fabriquer(modele, COMBOS[modele][k]).fit(X[tr], y[tr])
        proba[te] = m.predict_proba(X[te])[:, 1]
        base[te] = y[tr].mean()
        modeles[an] = m
        journal.append({"annee": an, "n_train": int(tr.sum()), "n_test": int(te.sum()),
                        "taux_train": float(y[tr].mean()), "choix": COMBOS[modele][k],
                        "pertes_cv": [round(p, 4) for p in pertes]})
    return proba, base, journal, modeles


# ---------------------------------------------------------------- portefeuille ---------------
class Portefeuille:
    """Contributions journalières précalculées par trade (100 $, 1 $ risqué, 2 places)."""

    def __init__(self, test: pd.DataFrame, s, debut: str, fin: str):
        self.t = test.reset_index(drop=True)
        self.jours = np.arange(int(pd.Timestamp(debut).timestamp()),
                               int(pd.Timestamp(fin).timestamp()) + 2 * J, J)
        self.ts, self.sortie = self.t["ts"].to_numpy(), self.t["exit_ts"].to_numpy()
        self.valeur1 = (self.t["entry"] / (self.t["entry"] - self.t["stop"])).to_numpy()
        cours = {}
        for sym in self.t["symbole"].unique():
            d = pd.read_csv(DOSSIER / f"{sym}.csv", usecols=["ts", "close"])
            cours[sym] = pd.Series(d["close"].to_numpy(float), index=d["ts"].to_numpy() + J).groupby(level=0).last()
        self.C, self.Cd = (np.zeros((len(self.t), len(self.jours))) for _ in range(2))
        for i, g in self.t.iterrows():
            g = g.to_dict()
            q = RISQUE / (g["entry"] - g["stop"])
            ouvert = (self.jours > g["ts"]) & (self.jours < g["exit_ts"])
            if ouvert.any():
                prix = cours[g["symbole"]].reindex(self.jours[ouvert], method="ffill").to_numpy()
                self.C[i, ouvert] = q * (prix - g["entry"])
                self.Cd[i, ouvert] = self.C[i, ouvert]
            self.C[i, self.jours >= g["exit_ts"]] = q * g["unit"]
            self.Cd[i, self.jours >= g["exit_ts"]] = q * doubler(g, s)["unit"]
        self.ans = (pd.Timestamp(fin) - pd.Timestamp(debut)).days / 365.25

    def prendre(self, idx: np.ndarray) -> np.ndarray:
        """Sous-ensemble de `idx` (trié par date) que 2 places permettent de prendre."""
        ouverts, pris = [], []
        for i in idx:
            ouverts = [f for f in ouverts if f > self.ts[i]]
            if len(ouverts) < PLACES:
                ouverts.append(self.sortie[i])
                pris.append(i)
        return np.array(pris, int)

    def mesure(self, idx: np.ndarray, m: np.ndarray, double: bool = False) -> dict:
        pris = self.prendre(idx)
        mult = m[pris] if len(pris) else m[:0]
        courbe = CAPITAL + ((self.Cd if double else self.C)[pris] * mult[:, None]).sum(axis=0)
        gain, baisse = float(courbe[-1] - CAPITAL), drawdown(courbe)
        return {"pris": pris, "gain": gain, "par_an": gain / self.ans, "baisse": baisse,
                "rapport": gain / self.ans / baisse if baisse > 0 else float("nan"), "courbe": courbe}

    def realise(self, pris: np.ndarray, m: np.ndarray) -> np.ndarray:
        """Gain réalisé de chaque trade pris (sortie dans la fenêtre), en dollars."""
        return np.array([m[i] * RISQUE * self.t.at[i, "unit"] / (self.t.at[i, "entry"] - self.t.at[i, "stop"])
                         for i in pris])


def multiplicateurs(p: np.ndarray, b: np.ndarray, valeur1: np.ndarray, politique: str) -> np.ndarray:
    if politique == "A":
        return np.ones_like(p)
    brut = np.clip(p / b, 0.5, 1.5)
    return np.minimum(brut, np.maximum(1.0, (CAPITAL / PLACES) / valeur1))   # taille coupée à la marge


# ---------------------------------------------------------------- critères -------------------
def evaluer_config(jeu: pd.DataFrame, modele: str, politique: str, s, portefeuille: Portefeuille,
                   proba, base, n_variantes: int) -> dict:
    test = jeu["annee"].isin(ANNEES_TEST).to_numpy()
    tous = np.flatnonzero(test)                                  # même ordre que le portefeuille
    p, b = proba[tous], base[tous]
    accepte = p >= b
    m = multiplicateurs(p, b, portefeuille.valeur1, politique)
    idx_mod = np.flatnonzero(accepte)
    idx_regle = np.arange(len(tous))
    un = np.ones(len(tous))
    regle = {d: portefeuille.mesure(idx_regle, un, d) for d in (False, True)}
    mod = {d: portefeuille.mesure(idx_mod, m, d) for d in (False, True)}

    c1 = all(mod[d]["gain"] > regle[d]["gain"] and mod[d]["rapport"] > regle[d]["rapport"]
             for d in (False, True))

    # 2. retrait au hasard du même nombre de trades
    rng = np.random.default_rng(GRAINE)
    n_garde, mult_acceptes = len(idx_mod), m[idx_mod]
    gains, rapports = [], []
    for _ in range(TIRAGES):
        garde = np.sort(rng.choice(len(tous), n_garde, replace=False))
        mm = np.ones(len(tous))
        if politique == "B":
            mm[garde] = rng.permutation(mult_acceptes)
        r = portefeuille.mesure(garde, mm)
        gains.append(r["gain"]), rapports.append(r["rapport"])
    gains, rapports = np.array(gains), np.nan_to_num(np.array(rapports), nan=-1e9)
    part_gain = float((mod[False]["gain"] > gains).mean())
    part_rapport = float((mod[False]["rapport"] > rapports).mean())
    c2 = part_gain >= 0.95 and part_rapport >= 0.95

    # 3. calibration
    y = jeu["etiquette"].to_numpy()[tous]
    brier, brier_ref = brier_score_loss(y, p), brier_score_loss(y, b)
    logit = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))
    pente = float(LogisticRegression(C=1e6, max_iter=5000).fit(logit[:, None], y).coef_[0, 0])
    tranches = pd.qcut(p, 5, duplicates="drop")
    fiab = pd.DataFrame({"p": p, "y": y}).groupby(tranches, observed=True).agg(
        n=("y", "size"), p_prevue=("p", "mean"), taux_reel=("y", "mean")).round(3)
    c3 = brier < brier_ref and 0.7 <= pente <= 1.3

    # 4. stabilité par année et par phase (gain réalisé par date de sortie / phase à la décision)
    def par_groupe(res, mult, cle):
        pris = res["pris"]
        gains_ = portefeuille.realise(pris, mult)
        return pd.Series(gains_, index=cle[pris]).groupby(level=0).sum() if len(pris) else pd.Series(dtype=float)
    annee_sortie = pd.to_datetime(portefeuille.sortie, unit="s").year.to_numpy()
    phase = jeu["phase"].to_numpy()[tous]
    comp = {}
    for nom, cle in (("annee", annee_sortie), ("phase", phase)):
        g_m = par_groupe(mod[False], m, cle)
        g_r = par_groupe(regle[False], un, cle)
        df = pd.concat([g_m.rename("modele"), g_r.rename("regle")], axis=1).fillna(0.0)
        comp[nom] = df.round(2).rename(index=str)
    a_ = comp["annee"].reindex([str(a) for a in ANNEES_TEST], fill_value=0.0)
    annees_ok = int((a_["modele"] >= a_["regle"]).sum())
    phases_ok = bool((comp["phase"]["modele"] >= comp["phase"]["regle"]).all()) and len(comp["phase"]) == 2
    c4 = annees_ok >= 2 and phases_ok

    # 5. significativité (écart mensuel modèle − règle, blocs = mois)
    mois = pd.period_range("2022-01", "2024-12", freq="M")
    def mensuel(res, mult):
        pris = res["pris"]
        mo = pd.PeriodIndex(pd.to_datetime(portefeuille.sortie[pris], unit="s"), freq="M")
        return pd.Series(portefeuille.realise(pris, mult), index=mo).groupby(level=0).sum().reindex(mois, fill_value=0.0)
    ecart = (mensuel(mod[False], m) - mensuel(regle[False], un)).to_numpy()
    p_brut = stats.chance_par_blocs(ecart, np.arange(len(ecart)), tirages=50_000, graine=GRAINE)
    p_corr = stats.p_corrigee(p_brut, n_variantes)
    c5 = p_corr < 0.10

    # 6. mieux qu'Earn
    c6 = mod[True]["par_an"] > 5.0
    # 7. échantillon
    n_total, n_test = len(jeu), len(tous)
    c7 = n_total >= 300 and n_test >= 100

    return {"modele": modele, "politique": politique, "n_acceptes": int(accepte.sum()), "n_signaux": len(tous),
            "regle": {("double" if d else "normal"): {k: v for k, v in regle[d].items() if k not in ("pris", "courbe")}
                      for d in (False, True)},
            "modele_res": {("double" if d else "normal"): {k: v for k, v in mod[d].items() if k not in ("pris", "courbe")}
                           for d in (False, True)},
            "hasard": {"part_gain_battu": part_gain, "part_rapport_battu": part_rapport},
            "calibration": {"brier": brier, "brier_constante": brier_ref, "pente": pente,
                            "fiabilite": fiab.reset_index(drop=True).to_dict("list")},
            "stabilite": {"annees_ok": annees_ok, "phases_ok": phases_ok,
                          "par_annee": comp["annee"].to_dict(), "par_phase": comp["phase"].to_dict()},
            "significativite": {"p_brut": p_brut, "p_corrigee": p_corr, "n_variantes": n_variantes},
            "criteres": {"1_gain": bool(c1), "2_hasard": bool(c2), "3_calibration": bool(c3),
                         "4_stabilite": bool(c4), "5_significativite": bool(c5), "6_earn": bool(c6),
                         "7_echantillon": bool(c7)}}


def benchmarks(test_debut: str, test_fin: str) -> dict:
    d = pd.read_csv(DOSSIER / "BTCUSDT.csv")
    c = pd.Series(d["close"].to_numpy(float), index=d["ts"].to_numpy() + J)
    a, b = int(pd.Timestamp(test_debut).timestamp()), int(pd.Timestamp(test_fin).timestamp()) + J
    w = c.loc[a:b]
    courbe = CAPITAL * w / w.iloc[0]
    ans = (pd.Timestamp(test_fin) - pd.Timestamp(test_debut)).days / 365.25
    return {"btc_gain": float(courbe.iloc[-1] - CAPITAL), "btc_par_an": float((courbe.iloc[-1] - CAPITAL) / ans),
            "btc_baisse": drawdown(courbe.to_numpy()), "earn_2": CAPITAL * 0.02, "earn_5": CAPITAL * 0.05}


def importance(jeu: pd.DataFrame, modeles: dict) -> pd.DataFrame:
    """Permutation (perte logarithmique) sur les données de test de chaque année, cumulée."""
    y_all, X_all = jeu["etiquette"].to_numpy(), jeu[NOMS].to_numpy(float)
    tot = np.zeros(len(NOMS))
    for an, m in modeles.items():
        te = (jeu["annee"] == an).to_numpy()
        r = permutation_importance(m, X_all[te], y_all[te], scoring="neg_log_loss", n_repeats=30,
                                   random_state=GRAINE)
        tot += r.importances_mean
    return pd.Series(tot / len(modeles), index=NOMS).sort_values(ascending=False)


def lancer(chemin: Path, s, n_variantes: int, avec_details: bool = True) -> dict:
    jeu = pd.read_csv(chemin)
    sortie = {"n_signaux_total": len(jeu), "journal": {}, "configs": {}}
    jeu = jeu.sort_values(["ts", "symbole"]).reset_index(drop=True)
    pf = Portefeuille(jeu[jeu["annee"].isin(ANNEES_TEST)].reset_index(drop=True), s, "2022-01-01", "2024-12-31")
    modeles_ajustes = {}
    for modele in ("M1", "M2"):
        proba, base, journal, ms = marche_avant(jeu, modele)
        sortie["journal"][modele] = journal
        modeles_ajustes[modele] = ms
        # le portefeuille ne contient que les signaux de test ; on aligne
        masque = jeu["annee"].isin(ANNEES_TEST).to_numpy()
        proba_t = np.full(len(jeu), np.nan)
        proba_t[masque] = proba[masque]
        base_t = np.full(len(jeu), np.nan)
        base_t[masque] = base[masque]
        for politique in POLITIQUES:
            sortie["configs"][f"{modele}-{politique}"] = evaluer_config(
                jeu, modele, politique, s, pf, proba_t, base_t, n_variantes)
        if avec_details:
            sortie.setdefault("importance", {})[modele] = importance(jeu, ms).round(5).to_dict()
            joblib.dump(ms, DOSSIER_R / f"modeles_{modele}.joblib")
    sortie["benchmarks"] = benchmarks("2022-01-01", "2024-12-31")
    return sortie


def main():
    s = load_settings()
    n_var = registre.nombre_de_variantes()
    assert n_var == 138, n_var
    principal = lancer(DOSSIER_R / "jeu_v4.csv", s, n_var)
    decale = lancer(DOSSIER_R / "jeu_v4_retard3.csv", s, n_var, avec_details=False)
    for nom, c in principal["configs"].items():
        c["criteres"]["8_fuite"] = bool(
            decale["configs"][nom]["criteres"]["1_gain"])
        c["tous_passes"] = all(c["criteres"].values())
    principal["lag3"] = {k: v["criteres"]["1_gain"] for k, v in decale["configs"].items()}
    principal["verdict"] = "ACCEPTE" if any(c["tous_passes"] for c in principal["configs"].values()) else "REJETE"
    (DOSSIER_R / "RESULTATS.json").write_text(json.dumps(principal, indent=1, default=float, ensure_ascii=False),
                                                 encoding="utf-8")
    print(json.dumps({"verdict": principal["verdict"], "benchmarks": principal["benchmarks"]}, indent=1))
    for nom, c in principal["configs"].items():
        print(f"\n== {nom} : {c['n_acceptes']}/{c['n_signaux']} acceptés")
        print("  règle  :", {d: round(v["gain"], 1) for d, v in c["regle"].items()},
              "rapport", {d: round(v["rapport"], 2) for d, v in c["regle"].items()},
              "baisse", round(c["regle"]["normal"]["baisse"], 1))
        print("  modèle :", {d: round(v["gain"], 1) for d, v in c["modele_res"].items()},
              "rapport", {d: round(v["rapport"], 2) for d, v in c["modele_res"].items()},
              "baisse", round(c["modele_res"]["normal"]["baisse"], 1))
        print("  critères :", c["criteres"], "=> tous passés" if c["tous_passes"] else "=> rejet")


if __name__ == "__main__":
    main()
