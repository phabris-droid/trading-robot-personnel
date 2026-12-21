"""Les trois filtres de recherche/financement/HYPOTHESE.md. Données publiques, aucune clé."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
import pandas as pd

from recherche.portage import donnees

J = 86_400
FENETRE, MINIMUM = 7, 3
SEUIL_ALERTE = 0.0009      # 0,09 % par jour


def telecharger(univers: dict[int, list[str]], fin: str) -> None:
    """Financement de chaque crypto pour les années où elle est dans l'univers (et le mois d'avant)."""
    dernier = pd.Period(fin, "M")
    taches = set()
    for an, syms in univers.items():
        mois = [m for m in pd.period_range(f"{an - 1}-12", f"{an}-12", freq="M") if m <= dernier]
        for s in [*syms, "BTCUSDT", "ETHUSDT"]:
            for nom in (s, f"1000{s}"):
                for m in mois:
                    taches.add((donnees.DOSSIER / "funding" / f"{nom}-{m}.csv",
                                f"{donnees.BASE}/fundingRate/{nom}/{nom}-fundingRate-{m}.zip"))
    (donnees.DOSSIER / "funding").mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60) as http, ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda t: donnees._fichier(http, *t), sorted(taches)))


def reglements(symbole: str) -> pd.Series:
    """Financements réglés (indice : seconde du règlement) de `symbole`, ou de `1000symbole`."""
    for nom in (symbole, f"1000{symbole}"):
        morceaux = []
        for f in sorted((donnees.DOSSIER / "funding").glob(f"{nom}-????-??.csv")):
            d = donnees._lire(f)
            if d is not None:
                morceaux.append(pd.Series(d[2].astype(float).to_numpy(),
                                          index=d[0].astype("int64").to_numpy() / 1000))
        if morceaux:
            s = pd.concat(morceaux).sort_index()
            return s[~s.index.duplicated()]
    return pd.Series(dtype=float)


def moyen_par_jour(taux: pd.Series, ts: int) -> float:
    """Financement moyen par jour sur les 7 jours strictement avant `ts` ; NaN si moins de 3 jours."""
    x = taux.index.to_numpy()
    a, b = np.searchsorted(x, [ts - FENETRE * J, ts], side="left")
    if b <= a or len(np.unique(x[a:b].astype("int64") // J)) < MINIMUM:
        return float("nan")
    jours = min(FENETRE, len(np.unique(x[a:b].astype("int64") // J)))
    return float(taux.to_numpy()[a:b].sum() / jours)


def garder(variante: str, ts: int, symbole: str, taux: dict[str, pd.Series]) -> bool:
    """Le signal de `symbole` décidé à `ts` est-il pris par la variante ?"""
    if variante == "V2":
        m = [moyen_par_jour(taux["BTCUSDT"], ts), moyen_par_jour(taux["ETHUSDT"], ts)]
        return bool(np.mean(m) > 0)                       # NaN -> refusé
    v = moyen_par_jour(taux.get(symbole, pd.Series(dtype=float)), ts)
    if variante == "V1":
        return not v > SEUIL_ALERTE                       # NaN -> passe
    return bool(v > 0)                                    # V3 ; NaN -> refusé
