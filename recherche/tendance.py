"""Suivi de tendance diversifié : règles de recherche/HYPOTHESE.md §6 à §8. Aucun paramètre ajusté."""
from __future__ import annotations

from math import sqrt

import numpy as np
import pandas as pd

SEANCES = 252
VARIANTES = ("V1", "V2", "V3", "V4", "V5")
FRAIS_FONDS, FRAIS_CRYPTO = 0.0005, 0.0015
FINANCEMENT_JOUR = 0.0002            # par jour calendaire, sur la valeur d'une position en fonds
EARN = 0.04


def disponibles(prix: pd.DataFrame, appartient: pd.DataFrame) -> pd.DataFrame:
    historique = prix.notna().rolling(SEANCES + 1).sum() >= SEANCES - 2
    return prix.notna() & historique & appartient


def signal(prix: pd.DataFrame, variante: str) -> pd.DataFrame:
    def signe(n):
        return np.sign(prix / prix.shift(n) - 1)

    if variante == "V1":
        return signe(252)
    if variante == "V4":
        return np.sign(prix - prix.rolling(200, min_periods=190).mean())
    s = (signe(21) + signe(63) + signe(252)) / 3
    return s.clip(lower=0) if variante == "V3" else s


def derniers_jours(index: pd.DatetimeIndex, frequence: str) -> pd.DatetimeIndex:
    """Dernière séance de chaque mois (ou semaine) COMPLÈTEMENT écoulé dans les données."""
    periode = index.to_period(frequence)
    fini = np.append(periode[1:] != periode[:-1], False)
    return index[fini]


def poids(prix, appartient, cryptos, variante, com=60, frequence="M") -> pd.DataFrame:
    """Poids DÉCIDÉS à la clôture de chaque séance (tenus jusqu'à la décision suivante)."""
    dispo = disponibles(prix, appartient)
    n = dispo.sum(axis=1).replace(0, np.nan)
    s = signal(prix, variante)
    s[cryptos] = s[cryptos].clip(lower=0)
    if variante == "V5":
        brut = s
    else:
        vol = prix.pct_change(fill_method=None).ewm(com=com, min_periods=60).std() * sqrt(SEANCES)
        plafond = pd.Series(5.0, index=prix.columns)
        plafond[cryptos] = 1.0
        brut = s * (0.40 / vol).clip(upper=plafond, axis=1)
    brut = brut.where(dispo).div(n, axis=0).fillna(0.0)
    cible = brut.loc[derniers_jours(prix.index, frequence)].reindex(prix.index, method="ffill").fillna(0.0)
    brute = cible.abs().sum(axis=1)
    return cible.mul((3.0 / brute).clip(upper=1.0).fillna(1.0), axis=0)


def rendements(prix, cible, cryptos, frais_x=1.0, financement=True) -> tuple[pd.Series, pd.DataFrame]:
    """Rendement net journalier. Décision à la clôture t, exécution à la clôture t+1 : le poids décidé
    en t ne touche que le rendement de la séance t+2."""
    tenu = cible.shift(2).fillna(0.0)
    r = prix.pct_change(fill_method=None).fillna(0.0)
    frais = pd.Series(FRAIS_FONDS, index=prix.columns)
    frais[cryptos] = FRAIS_CRYPTO
    jour = pd.Series(FINANCEMENT_JOUR * 365 / SEANCES if financement else 0.0, index=prix.columns)
    jour[cryptos] = 0.0
    par_marche = tenu * r - tenu.diff().abs().fillna(0.0) * frais * frais_x - tenu.abs() * jour
    return par_marche.sum(axis=1), par_marche


def panier(prix, appartient, cryptos) -> pd.Series:
    """Les mêmes marchés à parts égales, au comptant : frais, pas de financement."""
    dispo = disponibles(prix, appartient)
    brut = dispo.astype(float).div(dispo.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)
    cible = brut.loc[derniers_jours(prix.index, "M")].reindex(prix.index, method="ffill").fillna(0.0)
    return rendements(prix, cible, cryptos, financement=False)[0]


def mesures(r: pd.Series) -> dict:
    courbe = (1 + r).cumprod()
    ans = len(r) / SEANCES
    return {"an": float(courbe.iloc[-1] ** (1 / ans) - 1), "vol": float(r.std() * sqrt(SEANCES)),
            "sharpe": float(r.mean() / r.std() * sqrt(SEANCES)) if r.std() > 0 else 0.0,
            "creux": float((1 - courbe / courbe.cummax().clip(lower=1)).max())}


def ligne(nom: str, r: pd.Series) -> str:
    m = mesures(r)
    return (f"{nom:36s} {100 * m['an']:+6.1f} %/an  volatilité {100 * m['vol']:5.1f} %  "
            f"Sharpe {m['sharpe']:+.2f}  pire baisse {100 * m['creux']:4.1f} %")


def glissant(series: dict[str, pd.Series], debut: int = 2011) -> tuple[pd.Series, dict[int, str]]:
    """Chaque 1er janvier : la variante au meilleur Sharpe sur tout le passé, appliquée l'année."""
    annees = sorted({j.year for j in next(iter(series.values())).index if j.year >= debut})
    choix, morceaux = {}, []
    for an in annees:
        choix[an] = choisir(series, f"{an - 1}-12-31")
        r = series[choix[an]]
        morceaux.append(r[r.index.year == an])
    return pd.concat(morceaux), choix


def choisir(series: dict[str, pd.Series], jusqu: str) -> str:
    return max(series, key=lambda v: mesures(series[v].loc[:jusqu])["sharpe"])
