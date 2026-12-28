"""Registre de TOUS les essais de recherche, y compris les mauvais (sinon les p-values mentent).

Chaque ligne de registre_essais_recherche.jsonl est un essai. `variantes_nouvelles` compte les
hypothèses réellement nouvelles qu'il a testées : leur somme sert à corriger les p-values des
essais multiples (research.stats.p_corrigee).
"""
from __future__ import annotations

import json
from pathlib import Path

REGISTRE = Path(__file__).resolve().parent / "registre_essais_recherche.jsonl"
CLES = {"id", "date", "famille", "description", "variantes_nouvelles", "source", "resultat",
        "decision"}


def charger(chemin: Path = REGISTRE) -> list[dict]:
    return [json.loads(ligne) for ligne in chemin.read_text(encoding="utf-8").splitlines()
            if ligne.strip()]


def nombre_de_variantes(essais: list[dict] | None = None) -> int:
    return sum(e["variantes_nouvelles"] for e in (essais if essais is not None else charger()))


def ajouter(essai: dict, chemin: Path = REGISTRE) -> None:
    """Ajoute un essai en fin de registre (jamais de modification d'une ligne existante)."""
    manque = CLES - set(essai)
    if manque:
        raise ValueError(f"champs manquants : {sorted(manque)}")
    if any(e["id"] == essai["id"] for e in charger(chemin)):
        raise ValueError(f"essai déjà enregistré : {essai['id']}")
    with chemin.open("a", encoding="utf-8") as f:
        f.write(json.dumps(essai, ensure_ascii=False) + "\n")
