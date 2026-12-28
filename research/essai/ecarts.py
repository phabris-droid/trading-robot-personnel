"""Ce que le backtest aurait fait, face à ce que l'essai a fait : un écart signale une erreur de
l'essai ou un défaut du backtest."""
from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd

from research import simulation as sim
from research.essai.moteur import JOUR, STRATEGIE

COLONNES = ["jour", "marche", "statut", "raison", "entree_essai", "entree_backtest", "sortie_essai",
            "sortie_backtest", "r_essai", "r_backtest"]
ECART_R = 0.10            # au-delà, les deux issues sont jugées différentes


def backtest(s, marche: str, jours: pd.DataFrame, debut: float) -> list[dict]:
    """Trades que le backtest aurait pris depuis `debut` (une position à la fois)."""
    index = next(i for i, m in enumerate(s.markets) if m.symbol == marche)
    signaux, _ = sim.signaux((index, STRATEGIE), df=jours.reset_index(drop=True), depuis=debut)
    libre, trades = 0, []
    for g in signaux:
        if g["ts"] >= libre and not g["refus"]:
            trades.append(g)
            libre = 2 ** 62 if g["ouverte"] else g["exit_ts"]
    return trades


def comparer(etat: dict, marche: str, attendus: list[dict]) -> list[dict]:
    essai = {t["signal_ts"]: t for t in etat["fermees"] if t["marche"] == marche}
    if marche in etat["positions"]:
        essai[etat["positions"][marche]["signal_ts"]] = etat["positions"][marche]
    voulus = {g["ts"]: g for g in attendus}
    refus = {r["signal_ts"]: r["raison"] for r in etat["refus"] if r["marche"] == marche}
    lignes = []
    for ts in sorted(set(essai) | set(voulus)):
        a, b = essai.get(ts), voulus.get(ts)
        ligne = dict.fromkeys(COLONNES, "")
        ligne.update(jour=pd.Timestamp(ts - JOUR, unit="s").strftime("%Y-%m-%d"), marche=marche)
        if a:
            ligne.update(entree_essai=a["entree"], sortie_essai=a.get("sortie", ""),
                         r_essai=a.get("r", ""))
        if b:
            ligne.update(entree_backtest=b["entry"], r_backtest="" if b["ouverte"] else b["r"])
            if not b["ouverte"]:
                ligne["sortie_backtest"] = b["entry"] + b["unit"]        # sortie nette des frais
        if a and b:
            a_fini, b_fini = "r" in a, not b["ouverte"]
            different = a_fini != b_fini or (a_fini and abs(a["r"] - b["r"]) > ECART_R)
            ligne["statut"] = "écart" if different else "identique"
        else:
            ligne["statut"] = "manqué par l'essai" if b else "en trop dans l'essai"
            ligne["raison"] = refus.get(ts, "")
        lignes.append(ligne)
    return lignes


def ecrire(lignes: list[dict], chemin: Path) -> None:
    with chemin.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, COLONNES)
        w.writeheader()
        w.writerows(lignes)
