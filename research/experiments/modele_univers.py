"""Modèle filtrant la cassure en 1 jour, appris sur toutes les cryptos (recherche/MODELE_PROTOCOLE.md).

    PYTHONPATH=../essai_a_blanc/lib python -m research.experiments.modele_univers
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tradebot.settings import load_settings
from tradebot.strategies.indicators import atr

from research.couts import doubler
from research.experiments.controle_desk import J, annee, drawdown, rejouer, series
from research.experiments.suivi import prendre
from research.experiments.univers import DOSSIER, EXCLUS


def informations(d: pd.DataFrame, btc: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par bougie, calculée avec cette bougie et les précédentes seulement."""
    c, v = d["close"], d["volume_usdt"]
    a = atr(d, 14)
    x = pd.DataFrame({
        "volatilite": a / c, "regime_vol": a / a.rolling(50).mean(),
        "depassement": (c - d["high"].rolling(20).max().shift()) / a,
        **{f"rdt_{n}": c / c.shift(n) - 1 for n in (5, 20, 60, 120)},
        "tendance": c / c.rolling(200).mean() - 1,
        "volume": v.rolling(5).mean() / v.rolling(100).mean(), "taille": np.log1p(v.rolling(30).mean()),
        "age": np.arange(len(d)), "meche": (d["high"] - c) / (d["high"] - d["low"]),
    })
    x.index = d["ts"] + J                      # instant de clôture
    return x.join(btc)


def main():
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
    data = pd.DataFrame(lignes).replace([np.inf, -np.inf], np.nan)
    colonnes = list(informations(b, btc).columns)
    data["an"] = data["ts"].map(annee)
    vol = pd.DataFrame(volumes)
    tradable = np.zeros(len(data), bool)
    for an in range(2020, annee(fin) + 1):
        tete = set(vol.loc[an - 1].dropna().nlargest(16).index)
        tradable |= (data["an"] == an).to_numpy() & data["symbole"].isin(tete).to_numpy()
    print(f"{len(data)} signaux de {data['symbole'].nunique()} cryptos ; {tradable.sum()} testés")

    modeles = {
        "arbres boostés": HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                                        min_samples_leaf=100, random_state=1),
        "linéaire": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=100.0)),
    }
    test = data[tradable].copy()
    for nom, m in modeles.items():
        test[nom] = np.nan
        for an in sorted(test["an"].unique()):
            passe = data[data["exit_ts"] < int(pd.Timestamp(year=an, month=1, day=1).timestamp())]
            m.fit(passe[colonnes], passe["r"])
            sel = test["an"] == an
            test.loc[sel, nom] = m.predict(test.loc[sel, colonnes])

    def portefeuille(t: pd.DataFrame):
        pris = prendre(t.to_dict("records"))
        courbe = np.cumsum([0.0] + [x["r"] for x in sorted(pris, key=lambda x: x["exit_ts"])])
        ans = (test["ts"].max() - test["ts"].min()) / (365.25 * J)
        return courbe[-1] / ans, drawdown(courbe), len(pris)

    def afficher(nom, t):
        gain, creux, n = portefeuille(t)
        print(f"{nom:16s} signaux {len(t):4d}  moyenne {t['r'].mean():+.3f} R  frais x2 {t['double'].mean():+.3f}  "
              f"2025-26 {t[t['an'] >= 2025]['r'].mean():+.3f}  portefeuille {gain:+.1f} $/an "
              f"(pire baisse {creux:.1f} $, {n} trades)")
        return gain

    reference = afficher("sans modèle", test)
    mois = (test["ts"] // int(30.44 * J)).to_numpy()
    uniques = np.unique(mois)
    for nom in modeles:
        garde = (test[nom] > 0).to_numpy()
        gain = afficher(nom, test[garde])
        r = test["r"].to_numpy()
        somme = np.array([r[mois == m].sum() for m in uniques])
        nombre = np.array([(mois == m).sum() for m in uniques])
        somme_g = np.array([r[(mois == m) & garde].sum() for m in uniques])
        nombre_g = np.array([((mois == m) & garde).sum() for m in uniques])
        tir = np.random.default_rng(1).integers(0, len(uniques), (20_000, len(uniques)))
        ecart = somme_g[tir].sum(1) / nombre_g[tir].sum(1) - somme[tir].sum(1) / nombre[tir].sum(1)
        hasard = float((ecart <= 0).mean())
        t = test[garde]
        conditions = [t["r"].mean() > test["r"].mean() and hasard < 0.025, gain > reference and gain > 4,
                      t["double"].mean() > 0,
                      t[t["an"] >= 2025]["r"].mean() > test[test["an"] >= 2025]["r"].mean()]
        print(f"  hasard de l'écart : {hasard:.3f} ; conditions : "
              f"{' '.join('oui' if c else 'NON' for c in conditions)} -> "
              f"{'SUCCÈS' if all(conditions) else 'REJETÉ'}")
    for an in sorted(test["an"].unique()):
        a = test[test["an"] == an]
        print(an, f"sans {a['r'].mean():+.3f} ({len(a)})", " ".join(
            f"| {n} {a[a[n] > 0]['r'].mean():+.3f} ({int((a[n] > 0).sum())})" for n in modeles))


if __name__ == "__main__":
    main()
