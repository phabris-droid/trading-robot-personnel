"""Ouverture UNIQUE des données mises de côté (2025-01-01 -> 2026-11-30) pour la variante retenue
en construction (V1).

    python -m recherche.financement.final
"""
from __future__ import annotations

from pathlib import Path

from recherche.financement.analyse import meilleur, rapport

DEBUT, FIN, VARIANTE = "2025-01-01", "2026-11-30", "V1"
TEMOIN = Path(__file__).with_name("FINAL_UTILISE.txt")


def main():
    if TEMOIN.exists():
        raise SystemExit("Les données mises de côté ont déjà été ouvertes pour cette piste.")
    TEMOIN.write_text(f"Ouvert une fois pour {VARIANTE}, {DEBUT} -> {FIN}.\n", encoding="utf-8")
    res = rapport(DEBUT, FIN, [VARIANTE])
    print("\nACCEPTÉ" if meilleur(res[VARIANTE], res["ref"]) else "\nREJETÉ")


if __name__ == "__main__":
    main()
