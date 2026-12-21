"""Construction 2020-2024 : quatre variantes et contrôles.

    python -m recherche.portage.analyse
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from research import registre, stats

from recherche.portage import donnees, strategie as st

DEBUT, FIN = "2020-01-08", "2024-12-31"


def preparer(fin: str):
    spot, volume = donnees.comptant(fin)
    perp, haut, taux = donnees.perpetuels(fin)
    spot = spot.loc["2020-01-01":fin]
    return spot, perp.reindex(spot.index), haut.reindex(spot.index), taux.reindex(spot.index), \
        donnees.classement(volume).reindex(spot.index, fill_value=False)


def references(spot: pd.DataFrame, tete: pd.DataFrame) -> dict[str, pd.Series]:
    r = spot.pct_change(fill_method=None)
    dimanches = spot.index[spot.index.day_of_week == 6]
    t = tete.reindex(columns=spot.columns, fill_value=False).loc[dimanches].astype(float)
    w = t.div(t.sum(axis=1), axis=0).reindex(spot.index, method="ffill").shift(2).fillna(0.0)
    panier = (w * r.fillna(0.0) - w.diff().abs().fillna(0.0) * (st.FRAIS_COMPTANT + 0.0005)).sum(axis=1)
    return {"acheter-et-garder BTC": r["BTCUSDT"].fillna(0.0), "panier des 20 (égales)": panier}


def main():
    donnees.telecharger("2020-01-01", FIN)
    spot, perp, haut, taux, tete = preparer(FIN)
    cibles = {v: st.poids(v, spot, perp, taux, tete) for v in st.VARIANTES}
    nets, liq = {}, {}
    for v, w in cibles.items():
        r, liq[v] = st.rendements(w, spot, perp, haut, taux)
        nets[v] = r.loc[DEBUT:]
    refs = {k: v.loc[DEBUT:] for k, v in references(spot, tete).items()}

    print(f"\n== Construction {DEBUT} -> {FIN}, nette")
    for v in st.VARIANTES:
        print(st.ligne(v, nets[v]), f" liquidations {liq[v]}  "
              f"capital placé {200 * cibles[v].loc[DEBUT:].sum(axis=1).mean():.0f} %")
    for nom, r in refs.items():
        print(st.ligne(nom, r))
    print("Earn : +2 à +5 %/an (2 à 5 $)")
    cand = st.choisir(nets)
    w = cibles[cand]
    print("CANDIDATE :", cand)
    print(st.ligne("frais et glissement doublés",
                   st.rendements(w, spot, perp, haut, taux, frais_x=2)[0].loc[DEBUT:]))
    print(st.ligne("sans aucun frais", st.rendements(w, spot, perp, haut, taux, frais_x=0)[0].loc[DEBUT:]))

    print("\n== Par année (V1 V2 V3 V4 | BTC)")
    for an in range(2020, 2025):
        print(an, " ".join(f"{100 * ((1 + nets[v][str(an)]).prod() - 1):+6.1f} %" for v in st.VARIANTES),
              f"| {100 * ((1 + refs['acheter-et-garder BTC'][str(an)]).prod() - 1):+6.0f} %")
    btc = spot["BTCUSDT"]
    haussier = (btc > btc.rolling(200, min_periods=60).mean()).shift(2).fillna(False).astype(bool).loc[DEBUT:]
    for nom, m in (("BTC au-dessus de sa moyenne 200 j", haussier), ("BTC en dessous", ~haussier)):
        print(st.ligne(f"{cand}, {nom}", nets[cand][m]))

    print("\n== Contrôles")
    for coupe in ("2021-05-20", "2022-11-09", "2023-08-31"):
        court = st.poids(cand, *(x.loc[:coupe] for x in (spot, perp, taux, tete)))
        ecart = float(np.abs(court - w.loc[:coupe].reindex(columns=court.columns)).to_numpy().max())
        print(f"regard vers l'avenir, coupure {coupe} : écart {ecart:.1e}")
    ecart_base = (spot.pct_change(fill_method=None) - perp.pct_change(fill_method=None)).reindex(
        columns=w.columns)
    extreme = ecart_base.where(w.shift(2) > 0).stack()
    print(f"plus grands écarts comptant-perpétuel subis en un jour : {100 * extreme.min():+.1f} % / "
          f"{100 * extreme.max():+.1f} %")
    mois = (1 + nets[cand]).resample("ME").prod() - 1
    print(f"5 meilleurs mois : {100 * mois.nlargest(5).sum():+.1f} % sur {100 * mois.sum():+.1f} % au total ; "
          f"mois négatifs {int((mois < 0).sum())}/{len(mois)}")
    sem = ((1 + nets[cand]).resample("W").prod() - 1).to_numpy()
    n = registre.nombre_de_variantes()
    sr, attendu, proba = stats.sharpe_degonfle(sem, n)
    print(f"essais multiples ({n}) : Sharpe hebdomadaire {sr:.3f}, maximum du hasard {attendu:.3f}, "
          f"Sharpe dégonflé {proba:.2f}")
    print("symboles les plus tenus :", ", ".join(
        f"{k[:-4]} {v:.0f}" for k, v in (w > 0).sum().nlargest(12).items()))
    print(pd.Series({v: st.mesures(nets[v])["an"] for v in st.VARIANTES}).round(3).to_dict())


if __name__ == "__main__":
    main()
