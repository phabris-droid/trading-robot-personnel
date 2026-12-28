"""Outils communs : emplacement des données, regroupement de bougies, variables d'apprentissage."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

from tradebot.strategies.indicators import adx, atr, ema, rsi

# Données historiques : hors dépôt (≈ 15 Mo de CSV). Surchargeable par RESEARCH_DATA.
DATA = Path(os.environ.get("RESEARCH_DATA") or Path(__file__).resolve().parents[2] / "donnees_5_ans")
YEAR = 12 * 30.44 * 86_400          # une « année » de 12 mois de 30,44 jours, en secondes


def grouper(df: pd.DataFrame, secondes: int) -> pd.DataFrame:
    """Regroupe des bougies fines en bougies de `secondes` (4 h = 14 400, 1 jour = 86 400)."""
    g = df.groupby(df["ts"] // secondes)
    return g.agg(ts=("ts", "first"), close_ts=("close_ts", "last"), open=("open", "first"),
                 high=("high", "max"), low=("low", "min"), close=("close", "last"),
                 volume=("volume", "sum")).reset_index(drop=True)


def variables(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Variables des modèles d'apprentissage, calculées sur des bougies TERMINÉES seulement.
    Renvoie (tableau des variables, ATR). Aucune ne regarde vers l'avenir."""
    c, a = df["close"], atr(df, 14)
    f = {f"ret{n}": (c - c.shift(n)) / a for n in (1, 3, 6, 12, 24, 72, 168)}
    f.update({f"ema{n}": (c - ema(c, n)) / a for n in (20, 50, 200)})
    f["rsi"] = rsi(c, 14)
    f["adx"] = adx(df, 14)
    f["vol"] = a / a.rolling(100).mean()
    for n in (20, 100):
        lo, hi = df["low"].rolling(n).min(), df["high"].rolling(n).max()
        f[f"pos{n}"] = (c - lo) / (hi - lo)
    f["volume"] = df["volume"] / df["volume"].rolling(100).mean()
    heure = pd.to_datetime(df["ts"], unit="s").dt
    f["heure"], f["jour"] = heure.hour, heure.day_of_week
    return pd.DataFrame(f).replace([np.inf, -np.inf], np.nan).to_numpy(float), a.to_numpy()
