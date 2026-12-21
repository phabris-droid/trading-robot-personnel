"""Constitue le jeu de signaux étiquetés 2020-2024 (PLAN.md §2 à §4). 2025-2026 n'est jamais lu.

    PYTHONPATH=recherche/modele-v4 python recherche/modele-v4/constituer.py [retard_onchain]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from research.experiments.controle_desk import rejouer, series
from research.experiments.univers import DOSSIER
from tradebot.settings import load_settings

from decalage import J
from recherche.financement.reference import univers_annuel
from variables import Donnees, techniques, toutes

DEBUT, FIN = "2020-01-01", "2024-12-31"
SORTIE = Path(__file__).resolve().parent / "resultats"


def construire(retard_onchain: int = 1) -> pd.DataFrame:
    s = load_settings()
    p = s.strategies.params("breakout")
    a = int(pd.Timestamp(DEBUT).timestamp())
    b = int(pd.Timestamp(FIN).timestamp()) + J              # clôture de la dernière bougie
    univers = univers_annuel(range(2020, 2025))
    donnees = Donnees.depuis_disque(retard_onchain)
    btc = pd.read_csv(DOSSIER / "BTCUSDT.csv")
    btc = pd.Series(btc["close"].to_numpy(float), index=btc["ts"].to_numpy())
    btc = btc[btc.index < b - J + 1]
    lignes, ouverts_fin = [], 0
    for sym in sorted({x for v in univers.values() for x in v}):
        for morceau, _ in series(DOSSIER / f"{sym}.csv", b):
            morceau = morceau[morceau["ts"] < b].reset_index(drop=True)
            if not len(morceau):
                continue
            spot = pd.Series(morceau["close"].to_numpy(float), index=morceau["ts"].to_numpy())
            for t in rejouer(morceau, p, s, mort=True):
                if not a < t["ts"] <= b:
                    continue
                annee = pd.Timestamp(t["ts"] - 1, unit="s").year
                if sym not in univers[annee]:
                    continue
                if t["exit_ts"] >= b:                       # issue inconnue : écarté (PLAN.md §3)
                    ouverts_fin += 1
                    continue
                i = int(np.searchsorted(morceau["ts"].to_numpy(), t["ts"] - J))
                var = toutes(donnees, sym, t["ts"], spot, techniques(morceau, i, p, s.strategies.atr_period),
                             btc, univers[annee])
                phase = 1 if var["tendance_btc"] >= 0 else 0
                lignes.append({**t, "symbole": sym, "annee": annee, "etiquette": int(t["unit"] > 0),
                               "duree_j": (t["exit_ts"] - t["ts"]) / J, "phase": phase, **var})
    jeu = pd.DataFrame(lignes).sort_values(["ts", "symbole"]).reset_index(drop=True)
    jeu.attrs["ouverts_fin"] = ouverts_fin
    return jeu


def main():
    retard = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    jeu = construire(retard)
    SORTIE.mkdir(exist_ok=True)
    nom = SORTIE / ("jeu_v4.csv" if retard == 1 else f"jeu_v4_retard{retard}.csv")
    jeu.to_csv(nom, index=False)
    print(f"{len(jeu)} signaux étiquetés ; écartés (issue inconnue au 31/12/2024) : {jeu.attrs['ouverts_fin']}")
    print(jeu.groupby("annee").agg(n=("etiquette", "size"), gagnants=("etiquette", "mean")).round(3))
    print(f"durée > 90 jours : {(jeu['duree_j'] > 90).sum()} ; durée maximale {jeu['duree_j'].max():.0f} j")
    print("part de valeurs absentes par variable :")
    from variables import NOMS
    print(jeu[NOMS].isna().mean().round(2).to_string())
    print(f"écrit : {nom}")


if __name__ == "__main__":
    main()
