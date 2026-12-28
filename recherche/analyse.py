"""Construction (jusqu'au 21 décembre 2024) : les 5 variantes, test glissant et contrôles.

    python -m recherche.analyse
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from research import registre, stats

from recherche import donnees, tendance as t

MESURE = "2008-01-01"          # 2007 sert à démarrer les calculs


def main():
    prix, app, cryptos = donnees.charger()
    print(f"construction : {prix.index[0].date()} -> {prix.index[-1].date()}, {prix.shape[1]} séries, "
          f"cryptos : {', '.join(c[:-4] for c in cryptos)}")
    saut = prix.drop(columns=cryptos).pct_change(fill_method=None).abs().max()
    print("plus gros saut journalier des fonds :", saut.idxmax(), f"{100 * saut.max():.0f} %")
    cibles = {v: t.poids(prix, app, cryptos, v) for v in t.VARIANTES}
    nets = {v: t.rendements(prix, cibles[v], cryptos)[0].loc[MESURE:] for v in t.VARIANTES}
    base = t.panier(prix, app, cryptos).loc[MESURE:]
    btc = prix["BTCUSDT"].pct_change(fill_method=None).dropna()

    print("\n== Les 5 variantes, 2008-2024, nettes")
    for v in t.VARIANTES:
        print(t.ligne(v, nets[v]))
    print(t.ligne("panier à parts égales (comptant)", base))
    print(t.ligne(f"BTC depuis {btc.index[0].date()}", btc))

    wf, choix = t.glissant(nets)
    print("\n== Test glissant 2011-2024")
    print("choix par année :", " ".join(f"{a}:{v}" for a, v in choix.items()))
    print(t.ligne("test glissant", wf))
    print(t.ligne("panier, même période", base.loc[wf.index[0]:]))
    candidate = t.choisir(nets, donnees.FIN_CONSTRUCTION)
    print("CANDIDATE pour les données mises de côté :", candidate)
    c = cibles[candidate]

    print("\n== Coûts (candidate)")
    print(t.ligne("frais doublés", t.rendements(prix, c, cryptos, frais_x=2)[0].loc[MESURE:]))
    print(t.ligne("financement nul (institutionnel)",
                  t.rendements(prix, c, cryptos, financement=False)[0].loc[MESURE:]))
    print(t.ligne("frais et financement nuls",
                  t.rendements(prix, c, cryptos, frais_x=0, financement=False)[0].loc[MESURE:]))
    print("\n== Sensibilité (jamais éligible)")
    for nom, kw in (("volatilité 30 séances", {"com": 30}), ("volatilité 90 séances", {"com": 90}),
                    ("rééquilibrage hebdomadaire", {"frequence": "W"})):
        w = t.poids(prix, app, cryptos, candidate, **kw)
        print(t.ligne(nom, t.rendements(prix, w, cryptos)[0].loc[MESURE:]))

    r = nets[candidate]
    print("\n== Par année (candidate | panier)")
    for an in sorted(set(r.index.year)):
        a, b = r[r.index.year == an], base[base.index.year == an]
        print(f"{an} : {100 * ((1 + a).prod() - 1):+6.1f} % | {100 * ((1 + b).prod() - 1):+6.1f} %")
    spy = prix["SPY"]
    haut = (spy > spy.rolling(200).mean()).shift(2).fillna(False).astype(bool).loc[MESURE:]
    for nom, masque in (("actions en hausse (SPY > 200 j)", haut), ("actions en baisse", ~haut)):
        print(t.ligne(nom, r[masque]))
    mois = (1 + r).resample("ME").prod() - 1
    meilleurs = mois.nlargest(5)
    print(f"gain total (somme des mois) {100 * mois.sum():+.1f} %, dont 5 meilleurs mois "
          f"{100 * meilleurs.sum():+.1f} % ; sans eux {100 * (mois.sum() - meilleurs.sum()):+.1f} %")
    _, pm = t.rendements(prix, c, cryptos)
    pm = pm.loc[MESURE:].sum()
    classes = dict(donnees.FONDS) | {"cryptos": cryptos}
    print("apport par classe (somme des rendements) :",
          ", ".join(f"{k} {100 * pm[v].sum():+.1f} %" for k, v in classes.items()))

    print("\n== Regard vers l'avenir : données coupées à 3 dates")
    for coupe in ("2012-06-15", "2018-03-09", "2022-10-20"):
        w = t.poids(prix.loc[:coupe], app.loc[:coupe], cryptos, candidate)
        ecart = float(np.abs(w - c.loc[:coupe]).to_numpy().max())
        print(f"coupure {coupe} : écart maximal des poids {ecart:.2e}")

    n = registre.nombre_de_variantes()
    sr, attendu, proba = stats.sharpe_degonfle(mois.to_numpy(), n)
    print(f"\n== Essais multiples ({n}) : Sharpe mensuel {sr:.3f}, maximum attendu du hasard "
          f"{attendu:.3f}, Sharpe dégonflé {proba:.2f}")
    investi = c.loc[MESURE:].abs()
    print(f"taille médiane d'une position avec 100 $ : {100 * investi[investi > 0].stack().median():.1f} $ ; "
          f"positions simultanées (médiane) : {int((investi > 0).sum(axis=1).median())} ; "
          f"exposition brute médiane {100 * investi.sum(axis=1).median():.0f} $")
    return pd.DataFrame(nets)


if __name__ == "__main__":
    main()
