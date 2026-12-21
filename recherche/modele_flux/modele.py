"""Modèle filtrant la cassure en 1 jour avec de nouvelles données (PROTOCOLE.md).

    PYTHONPATH=../essai_a_blanc/lib python -m recherche.modele_flux.modele
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from research.couts import doubler
from research.experiments.controle_desk import J, annee, drawdown, rejouer, series
from research.experiments.modele_univers import informations
from research.experiments.suivi import prendre
from research.experiments.univers import DOSSIER, EXCLUS
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tradebot.settings import load_settings

from recherche.modele_flux import donnees


def modeles():
    return {"arbres boostés": HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03,
                                                            max_iter=150, min_samples_leaf=100,
                                                            random_state=1),
            "linéaire": make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                                      StandardScaler(), Ridge(alpha=100.0))}


def preparer():
    s = load_settings(env={})
    p = s.strategies.params("breakout")
    fichiers = [f for f in sorted(DOSSIER.glob("*.csv")) if f.stem.removesuffix("USDT") not in EXCLUS]
    fin = max(int(pd.read_csv(f, usecols=["ts"])["ts"].iloc[-1]) for f in fichiers)
    b = pd.read_csv(DOSSIER / "BTCUSDT.csv")
    btc = pd.DataFrame({"btc_20": b["close"] / b["close"].shift(20) - 1,
                        "btc_tendance": b["close"] / b["close"].rolling(200).mean() - 1})
    btc.index = b["ts"] + J
    lignes, volumes = [], {}
    for f in fichiers:
        entier = pd.read_csv(f)
        volumes[f.stem] = entier.groupby(pd.to_datetime(entier["ts"], unit="s").dt.year)["volume_usdt"].sum()
        for d, mort in series(f, fin):
            trades = rejouer(d, p, s, mort)
            if not trades:
                continue
            x = informations(d, btc)
            for t in trades:
                lignes.append({**t, "symbole": f.stem, "double": doubler(t, s)["r"], **x.loc[t["ts"]]})
    prix = list(informations(b, btc).columns)

    donnees.telecharger([(x["symbole"], x["ts"]) for x in lignes])
    h = donnees.humeur(None)
    taux, cache = {}, {}

    def flux(sym):
        if sym not in cache:
            cache[sym] = donnees.flux(pd.read_csv(donnees.DOSSIER / "bougies" / f"{sym}.csv"))
        return cache[sym]

    nouveaux = []
    for x in lignes:
        sym, t = x["symbole"], x["ts"]
        a = flux(sym)
        v = dict(a.loc[t]) if t in a.index else {}
        v.update({f"btc_{k}": val for k, val in flux("BTCUSDT").loc[t].items()})
        v["financement"] = donnees.financement(taux, sym, t)
        v["btc_financement"] = donnees.financement(taux, "BTCUSDT", t)
        v.update(donnees.positions(sym, t))
        v.update(donnees.humeur_a(h, t))
        nouveaux.append(v)
    nouveaux = pd.DataFrame(nouveaux)
    data = pd.concat([pd.DataFrame(lignes), nouveaux], axis=1).replace([np.inf, -np.inf], np.nan)
    data["an"] = data["ts"].map(annee)
    vol = pd.DataFrame(volumes)
    tradable = np.zeros(len(data), bool)
    for an in range(2021, annee(fin) + 1):
        tete = set(vol.loc[an - 1].dropna().nlargest(16).index)
        tradable |= (data["an"] == an).to_numpy() & data["symbole"].isin(tete).to_numpy()
    return data, tradable, prix, list(nouveaux.columns)


def predire(data: pd.DataFrame, test: pd.DataFrame, colonnes: list[str], m) -> pd.Series:
    out = pd.Series(np.nan, index=test.index)
    for an in sorted(test["an"].unique()):
        passe = data[data["exit_ts"] < int(pd.Timestamp(year=an, month=1, day=1).timestamp())]
        m.fit(passe[colonnes].astype(float), passe["r"])
        sel = test["an"] == an
        out[sel] = m.predict(test.loc[sel, colonnes].astype(float))
    return out


def main():
    data, tradable, prix, neuf = preparer()
    test = data[tradable].copy()
    print(f"{len(data)} signaux de {data['symbole'].nunique()} cryptos pour apprendre ; "
          f"{len(test)} testés (2021-2026) ; {len(prix)} + {len(neuf)} informations")
    print("données présentes (part des signaux testés) : " + ", ".join(
        f"{k} {test[k].notna().mean():.0%}" for k in neuf))

    def portefeuille(t):
        pris = prendre(t.to_dict("records"))
        courbe = np.cumsum([0.0] + [x["r"] for x in sorted(pris, key=lambda x: x["exit_ts"])])
        ans = (test["ts"].max() - test["ts"].min()) / (365.25 * J)
        creux = drawdown(courbe)
        return courbe[-1] / ans, creux, len(pris)

    def afficher(nom, t):
        gain, creux, n = portefeuille(t)
        print(f"{nom:32s} signaux {len(t):4d}  moyenne {t['r'].mean():+.3f} R  frais x2 "
              f"{t['double'].mean():+.3f}  2025-26 {t[t['an'] >= 2025]['r'].mean():+.3f}  "
              f"{gain:+.1f} $/an  baisse {creux:.1f} $  ({n} trades)")
        return gain, gain / creux

    ref_gain, ref_rapport = afficher("sans modèle", test)
    mois = (test["ts"] // int(30.44 * J)).to_numpy()
    uniques = np.unique(mois)
    gardes = {}
    for nom in modeles():
        temoin = predire(data, test, prix, modeles()[nom]) > 0
        garde = predire(data, test, prix + neuf, modeles()[nom]) > 0
        gain_temoin, _ = afficher(f"{nom}, prix seuls", test[temoin])
        gain, rapport = afficher(f"{nom}, nouvelles données", test[garde])
        gardes[nom] = garde
        r, g = test["r"].to_numpy(), garde.to_numpy()
        somme = np.array([r[mois == m].sum() for m in uniques])
        nombre = np.array([(mois == m).sum() for m in uniques])
        somme_g = np.array([r[(mois == m) & g].sum() for m in uniques])
        nombre_g = np.array([((mois == m) & g).sum() for m in uniques])
        tir = np.random.default_rng(1).integers(0, len(uniques), (20_000, len(uniques)))
        ecart = (somme_g[tir].sum(1) / np.maximum(nombre_g[tir].sum(1), 1)
                 - somme[tir].sum(1) / nombre[tir].sum(1))
        hasard = float((ecart <= 0).mean())
        t = test[garde]
        conditions = [t["r"].mean() > test["r"].mean() and hasard < 0.025,
                      gain > ref_gain and gain > 4, rapport > ref_rapport, t["double"].mean() > 0,
                      t[t["an"] >= 2025]["r"].mean() > test[test["an"] >= 2025]["r"].mean(),
                      gain > gain_temoin]
        print(f"  hasard de l'écart : {hasard:.3f} ; conditions 1 à 6 : "
              f"{' '.join('oui' if c else 'NON' for c in conditions)} -> "
              f"{'SUCCÈS' if all(conditions) else 'REJETÉ'}")
    for an in sorted(test["an"].unique()):
        a = test["an"] == an
        print(an, f"sans {test[a]['r'].mean():+.3f} ({a.sum()})", " ".join(
            f"| {n} {test[a & g]['r'].mean():+.3f} ({int((a & g).sum())})" for n, g in gardes.items()))


if __name__ == "__main__":
    main()
