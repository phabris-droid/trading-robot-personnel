"""Construction 2020-2024 des trois filtres. Ne lit rien après le 31 décembre 2024.

    python -m recherche.financement.analyse
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd
from research import stats
from research.experiments.controle_desk import J
from research.experiments.suivi import prendre
from research.experiments.univers import DOSSIER
from tradebot.settings import load_settings

from recherche.financement import filtre
from recherche.financement.reference import (courbe, mesurer, signaux, texte, univers_annuel)

DEBUT, FIN = "2020-01-01", "2024-12-31"
NOMS = {"V1": "V1 alerte", "V2": "V2 humeur du marché", "V3": "V3 humeur par crypto"}
TIRAGES = 2000


def charger(debut: str, fin: str):
    s = load_settings(env={})
    univers = univers_annuel(range(int(debut[:4]), int(fin[:4]) + 1))
    filtre.telecharger(univers, fin)
    limite = pd.Timestamp(fin).timestamp() + J
    syms = sorted({x for v in univers.values() for x in v} | {"BTCUSDT", "ETHUSDT"})
    taux = {x: filtre.reglements(x) for x in syms}
    taux = {x: t[t.index < limite] for x, t in taux.items()}
    trades, cours = signaux(debut, fin, s)
    return s, trades, cours, taux


def appliquer(v: str, trades, taux):
    return [t for t in trades if filtre.garder(v, t["ts"], t["symbole"], taux)]


def meilleur(m: dict, ref: dict) -> bool:
    return (m["gain"] > ref["gain"] and m["rapport"] > ref["rapport"]
            and m["gain_double"] > ref["gain_double"])


def hasard(trades, garde: int, gain: float, cours, debut, fin, graine: int = 0) -> float:
    """Part des retraits au hasard du même nombre de signaux qui font au moins aussi bien."""
    rng = np.random.default_rng(graine)
    n = 0
    for _ in range(TIRAGES):
        idx = np.sort(rng.choice(len(trades), garde, replace=False))
        v = courbe(prendre([trades[i] for i in idx]), cours, debut, fin)
        n += v[-1] - 100 >= gain - 1e-9
    return (n + 1) / (TIRAGES + 1)


def difference(m: dict, ref: dict, debut: str) -> float:
    """Probabilité (blocs de mois) que le gain mensuel en plus soit dû au hasard."""
    d = pd.Series(m["courbe"] - ref["courbe"],
                  index=pd.date_range(debut, periods=len(ref["courbe"]), freq="D"))
    mois = d.resample("ME").last().diff().dropna().to_numpy()
    return stats.chance_par_blocs(mois, np.arange(len(mois)))


def phases(nom: str, trades) -> str:
    b = pd.read_csv(DOSSIER / "BTCUSDT.csv")
    au_dessus = dict(zip(b["ts"] + J, b["close"] > b["close"].rolling(200).mean(), strict=True))
    out = []
    for titre, val in (("BTC > moyenne 200 j", True), ("BTC en dessous", False)):
        r = [t["r"] for t in trades if bool(au_dessus.get(t["ts"])) is val]
        out.append(f"{titre} : n={len(r)} moy={np.mean(r) if r else float('nan'):+.3f} R")
    return f"  {nom:22s} " + "  |  ".join(out)


def rapport(debut: str, fin: str, variantes, avec_hasard: bool = True) -> dict:
    s, trades, cours, taux = charger(debut, fin)
    ref = mesurer(trades, cours, s, debut, fin)
    print(f"== {debut} -> {fin}")
    print(texte("règle seule", ref))
    res, gardes = {"ref": ref}, {}
    for v in variantes:
        gardes[v] = appliquer(v, trades, taux)
        m = res[v] = mesurer(gardes[v], cours, s, debut, fin)
        print(texte(NOMS[v], m))
        retires = [t["r"] for t in trades if not filtre.garder(v, t["ts"], t["symbole"], taux)]
        print(f"    signaux refusés : {len(retires)}, leur moyenne "
              f"{np.mean(retires) if retires else float('nan'):+.3f} R ; améliore les trois mesures : "
              f"{'oui' if meilleur(m, ref) else 'non'}")
        if avec_hasard and retires:
            print(f"    hasard (retrait aléatoire) p={hasard(trades, len(gardes[v]), m['gain'], cours, debut, fin):.3f}"
                  f" ; différence mensuelle p={min(1.0, 3 * difference(m, ref, debut)):.3f} (corrigé x3)")
    print("\n== par année (chaque année prise séparément, $)")
    for an in range(int(debut[:4]), int(fin[:4]) + 1):
        d, f = f"{an}-01-01", min(f"{an}-12-31", fin)
        ligne = []
        for nom, sel in [("seule", trades), *gardes.items()]:
            sel = [t for t in sel if pd.Timestamp(t["ts"] - 1, unit="s").year == an]
            m = mesurer(sel, cours, s, d, f)
            ligne.append(f"{nom} {m['gain']:+6.1f} (baisse {m['baisse']:.1f})")
        print(f"{an} : " + "  |  ".join(ligne))
    print("\n== par phase (tous les signaux)")
    for nom, sel in [("règle seule", trades), *((NOMS[v], g) for v, g in gardes.items())]:
        print(phases(nom, sel))
    inconnus = sum(not len(taux.get(t["symbole"], [])) for t in trades)
    print(f"signaux sans aucune donnée de financement : {inconnus} sur {len(trades)}")
    return res


def main():
    res = rapport(DEBUT, FIN, list(NOMS))
    passent = [v for v in NOMS if meilleur(res[v], res["ref"])]
    print("\navancent :", max(passent, key=lambda v: res[v]["rapport"]) if passent else "AUCUNE")


if __name__ == "__main__":
    sys.exit(main())
