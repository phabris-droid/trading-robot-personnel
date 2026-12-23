"""Manifeste des données historiques : ce qui a servi aux calculs, vérifiable par empreinte.

    python -m research.manifeste        écrit research/MANIFESTE_DONNEES.json
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from research.common import DATA

SORTIE = Path(__file__).resolve().parent / "MANIFESTE_DONNEES.json"


def decrire(chemin: Path) -> dict:
    df = pd.read_csv(chemin)
    pas = df["ts"].diff().dropna()
    return {
        "lignes": int(len(df)),
        "premiere_bougie": int(df["ts"].iloc[0]),
        "derniere_bougie": int(df["ts"].iloc[-1]),
        "trou_max_jours": round(float(pas.max()) / 86_400, 2) if len(pas) else 0.0,
        "doublons": int(df["ts"].duplicated().sum()),
        "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
    }


def manifeste(dossier: Path = DATA) -> dict:
    fichiers = sorted(dossier.glob("*.csv")) + sorted((dossier / "plus").glob("*.csv"))
    return {str(f.relative_to(dossier)).replace("\\", "/"): decrire(f) for f in fichiers}


if __name__ == "__main__":
    m = manifeste()
    SORTIE.write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(m)} fichiers décrits -> {SORTIE.name}")
