"""Statistiques de décision. Fonctions pures, testées : aucune ne lit de fichier ni de réseau."""
from __future__ import annotations

from math import ceil, sqrt
from statistics import NormalDist

import numpy as np


def erreur_type(r) -> float:
    r = np.asarray(r, float)
    return float(r.std(ddof=1) / sqrt(len(r)))


def stat_t(r) -> float:
    r = np.asarray(r, float)
    return float(r.mean() / erreur_type(r))


def chance_bootstrap(r, tirages: int = 50_000, graine: int = 1) -> float:
    """Probabilité qu'une moyenne au moins aussi bonne sorte du hasard, si la vraie espérance
    était nulle (trades indépendants, tirés avec remise après recentrage)."""
    r = np.asarray(r, float)
    nul = np.random.default_rng(graine).choice(r - r.mean(), (tirages, len(r))).mean(axis=1)
    return float((nul >= r.mean()).mean())


def chance_par_blocs(valeurs, blocs, tirages: int = 50_000, graine: int = 1) -> float:
    """Idem, mais on tire des BLOCS entiers (par exemple des mois) : des cryptos qui montent
    ensemble ne sont pas des trades indépendants. Renvoie P(moyenne ≤ 0 | rééchantillonnage),
    la même mesure que research.experiments.confirmation."""
    valeurs, blocs = np.asarray(valeurs, float), np.asarray(blocs)
    cles = np.unique(blocs)
    sommes = np.array([valeurs[blocs == k].sum() for k in cles])
    nombres = np.array([(blocs == k).sum() for k in cles])
    tirage = np.random.default_rng(graine).integers(0, len(cles), (tirages, len(cles)))
    moyennes = sommes[tirage].sum(axis=1) / nombres[tirage].sum(axis=1)
    return float((moyennes <= 0).mean())


def trades_necessaires(ecart_type: float, effet: float, alpha: float = 0.05,
                       puissance: float = 0.80) -> int:
    """Nombre de trades pour distinguer un gain moyen `effet` (en R) de zéro, test unilatéral."""
    nd = NormalDist()
    return ceil(((nd.inv_cdf(1 - alpha) + nd.inv_cdf(puissance)) * ecart_type / effet) ** 2)


def p_corrigee(p: float, n_essais: int) -> float:
    """Correction de Šidák pour `n_essais` variantes testées (au plus 1)."""
    if n_essais < 1:
        raise ValueError("n_essais doit être au moins 1")
    return float(1 - (1 - p) ** n_essais)


def seuil_corrige(alpha: float, n_essais: int) -> float:
    """Seuil de p à exiger pour garder un risque global `alpha` après `n_essais` essais."""
    return float(1 - (1 - alpha) ** (1 / n_essais))


def intervalle_confiance(r, niveau: float = 0.95) -> tuple[float, float]:
    """Intervalle de confiance normal de l'espérance (en R)."""
    r = np.asarray(r, float)
    z = NormalDist().inv_cdf(0.5 + niveau / 2)
    demi = z * erreur_type(r)
    return float(r.mean() - demi), float(r.mean() + demi)


def sans_les_meilleurs(r, k: int = 10) -> float:
    """Moyenne une fois retirés les k meilleurs trades : mesure la dépendance aux coups de chance."""
    r = np.sort(np.asarray(r, float))
    return float(r[:-k].mean())


def part_des_meilleurs(r, k: int = 10) -> float:
    """Part du gain total due aux k meilleurs trades."""
    r = np.sort(np.asarray(r, float))[::-1]
    return float(r[:k].sum() / r.sum())


def sharpe_degonfle(r, n_essais: int) -> tuple[float, float, float]:
    """Sharpe dégonflé (Bailey et López de Prado) : (Sharpe par trade, Sharpe maximal attendu du
    seul hasard après `n_essais` essais, probabilité que le vrai Sharpe dépasse ce maximum).
    Suppose des trades indépendants : optimiste si les marchés montent ensemble."""
    r = np.asarray(r, float)
    if n_essais < 2:
        raise ValueError("au moins 2 essais")
    n, sd = len(r), r.std(ddof=1)
    sr = r.mean() / sd
    z = (r - r.mean()) / r.std()
    asym, aplat = float((z ** 3).mean()), float((z ** 4).mean())
    nd, gamma = NormalDist(), 0.5772156649
    attendu = sqrt(1 / (n - 1)) * ((1 - gamma) * nd.inv_cdf(1 - 1 / n_essais)
                                   + gamma * nd.inv_cdf(1 - 1 / (n_essais * 2.718281828459)))
    ecart = sqrt(max(1e-12, 1 - asym * sr + (aplat - 1) / 4 * sr ** 2))
    return float(sr), float(attendu), float(nd.cdf((sr - attendu) * sqrt(n - 1) / ecart))
