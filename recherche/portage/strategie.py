"""Règles de recherche/portage/HYPOTHESE.md."""
from __future__ import annotations

from math import sqrt

import numpy as np
import pandas as pd

VARIANTES = ("V1", "V2", "V3", "V4")
SEUIL = 0.10
EARN_HAUT = 0.05
FRAIS_COMPTANT, FRAIS_PERP = 0.0010, 0.0005
MAJEURES = ("BTCUSDT", "ETHUSDT")
LIQUIDATION = 1.9


def poids(variante: str, spot, perp, taux, tete) -> pd.DataFrame:
    """Montant vendu (= acheté) par marché en fraction du capital, décidé chaque dimanche."""
    colonnes = [s for s in perp.columns if s in spot.columns and s in taux.columns]
    spot, perp, taux = (x.reindex(index=spot.index, columns=colonnes) for x in (spot, perp, taux))
    an7 = taux.rolling(7, min_periods=6).sum() * 365 / 7
    base = perp / spot
    ouvert = spot.notna() & perp.notna() & an7.notna() & (base > 0.9) & (base < 1.1)
    dimanches = spot.index[spot.index.day_of_week == 6]
    w = pd.DataFrame(0.0, index=dimanches, columns=colonnes)
    for j in dimanches:
        a, o = an7.loc[j], ouvert.loc[j]
        if variante in ("V1", "V2"):
            places = 2
            choix = [s for s in MAJEURES if o.get(s, False) and (variante == "V1" or a[s] > SEUIL)]
        else:
            places = 5
            liste = a[o & tete.reindex(columns=colonnes, fill_value=False).loc[j]]
            choix = list(liste[liste > (SEUIL if variante == "V4" else 0)].nlargest(places).index)
        w.loc[j, choix] = 0.5 / places
    return w.reindex(spot.index, method="ffill").fillna(0.0)


def rendements(cible, spot, perp, haut, taux, frais_x=1.0) -> tuple[pd.Series, int]:
    """(rendement net journalier, nombre de liquidations). Décidé à la clôture t, exécuté à la clôture
    t+1 : le premier rendement touché est celui de t+2."""
    c = cible.columns
    tenu = cible.shift(2).fillna(0.0)
    s, p = spot.reindex(columns=c), perp.reindex(index=spot.index, columns=c)
    rs, rp = s.pct_change(fill_method=None).fillna(0.0), p.pct_change(fill_method=None).fillna(0.0)
    f = taux.reindex(index=spot.index, columns=c).fillna(0.0)
    brut = tenu * (f + rs - rp)
    liquidations = 0
    h = haut.reindex(index=spot.index, columns=c)
    semaine = (cible.index.day_of_week == 0).cumsum()          # chaque lundi ouvre une semaine
    for sym in c[(tenu != 0).any()]:
        entree = p[sym].where(cible.index.day_of_week == 0).ffill().shift(1)
        touche = (tenu[sym] > 0) & (h[sym] >= LIQUIDATION * entree)
        for n in pd.unique(semaine[touche.to_numpy()]):
            jours = cible.index[(semaine == n) | (semaine == n + 1)]
            j = next((x for x in jours if touche[x]), None)
            if j is None:
                continue
            i = cible.index.get_loc(j)
            perte = LIQUIDATION * entree[j] / p[sym].iat[i - 1] - 1
            brut.iat[i, c.get_loc(sym)] = tenu[sym].iat[i] * (rs[sym].iat[i] - perte)
            fin = next((k for k in range(i + 1, len(cible)) if cible.index[k].day_of_week == 1), len(cible))
            brut.iloc[i + 1:fin, c.get_loc(sym)] = 0.0
            liquidations += 1
    glissement = pd.Series(0.0005, index=c)
    glissement[[x for x in MAJEURES if x in c]] = 0.0002
    cout = (FRAIS_COMPTANT + FRAIS_PERP + 2 * glissement) * frais_x
    # sans levier, chaque lundi les deux jambes sont remises au même montant : des frais aussi
    lundis = s[cible.index.day_of_week == 0]
    bouge = lundis.pct_change(fill_method=None).abs().reindex(spot.index).fillna(0.0)
    reequilibrage = tenu * bouge * cout
    net = brut - tenu.diff().abs().fillna(0.0) * cout - reequilibrage
    return net.sum(axis=1), liquidations


def mesures(r: pd.Series) -> dict:
    courbe = (1 + r).cumprod()
    ans = len(r) / 365
    return {"an": float(courbe.iloc[-1] ** (1 / ans) - 1), "vol": float(r.std() * sqrt(365)),
            "sharpe": float(r.mean() / r.std() * sqrt(365)) if r.std() > 0 else 0.0,
            "creux": float((1 - courbe / np.maximum(courbe.cummax(), 1)).max())}


def ligne(nom: str, r: pd.Series) -> str:
    m = mesures(r)
    return (f"{nom:34s} {100 * m['an']:+6.1f} %/an ({100 * m['an']:+.1f} $ sur 100 $)  "
            f"pire baisse {100 * m['creux']:4.1f} %  Sharpe {m['sharpe']:+.2f}")


def choisir(series: dict[str, pd.Series]) -> str:
    """Le meilleur rendement parmi les variantes dont la pire baisse ne dépasse pas 10 %."""
    admises = [v for v in series if mesures(series[v])["creux"] <= 0.10]
    return max(admises or series, key=lambda v: mesures(series[v])["an"])
