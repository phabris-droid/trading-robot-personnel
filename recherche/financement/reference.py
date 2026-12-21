"""La cassure en 1 jour seule, en portefeuille (100 $, 1 $ risqué, 2 places), sur une période.

    python -m recherche.financement.reference 2025-01-01 2026-11-30
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd
from research.couts import doubler
from research.experiments.controle_desk import J, drawdown, rejouer, series
from research.experiments.suivi import prendre
from research.experiments.univers import DOSSIER, EXCLUS
from tradebot.settings import load_settings

TETE, RISQUE = 16, 1.0


def univers_annuel(annees, tete: int = TETE) -> dict[int, list[str]]:
    """Pour chaque année, les `tete` paires les plus échangées de l'année précédente."""
    vol = {}
    for f in sorted(DOSSIER.glob("*.csv")):
        if f.stem.removesuffix("USDT") in EXCLUS:
            continue
        d = pd.read_csv(f, usecols=["ts", "volume_usdt"])
        vol[f.stem] = d.groupby(pd.to_datetime(d["ts"], unit="s").dt.year)["volume_usdt"].sum().to_dict()
    return {a: sorted((s for s in vol if vol[s].get(a - 1, 0) > 0), key=lambda s: -vol[s][a - 1])[:tete]
            for a in annees}


def signaux(debut: str, fin: str, s) -> tuple[list[dict], dict[str, pd.Series]]:
    """Trades dont la décision tombe dans [debut, fin], sans aucune donnée après `fin`, et les
    clôtures quotidiennes. Une position ouverte au dernier jour est soldée au dernier prix."""
    t0, t1 = pd.Timestamp(debut), pd.Timestamp(fin)
    a, b = int(t0.timestamp()), int(t1.timestamp()) + J        # clôture de la dernière bougie
    univers = univers_annuel(range(t0.year, t1.year + 1))
    p = s.strategies.params("breakout")
    trades, cours = [], {}
    for sym in sorted({x for v in univers.values() for x in v}):
        for morceau, _ in series(DOSSIER / f"{sym}.csv", b):
            morceau = morceau[morceau["ts"] < b].reset_index(drop=True)
            if not len(morceau):
                continue
            cours.setdefault(sym, []).append(
                pd.Series(morceau["close"].to_numpy(float), index=morceau["ts"].to_numpy() + J))
            for t in rejouer(morceau, p, s, mort=True):
                if a < t["ts"] <= b and sym in univers[pd.Timestamp(t["ts"] - 1, unit="s").year]:
                    trades.append({**t, "symbole": sym})
    return trades, {k: pd.concat(v).groupby(level=0).last() for k, v in cours.items()}


def courbe(pris: list[dict], cours: dict[str, pd.Series], debut: str, fin: str) -> np.ndarray:
    """Capital jour par jour (100 $ au départ), positions ouvertes évaluées à la clôture."""
    jours = np.arange(int(pd.Timestamp(debut).timestamp()), int(pd.Timestamp(fin).timestamp()) + 2 * J, J)
    v = np.full(len(jours), 100.0)
    for t in pris:
        q = RISQUE / (t["entry"] - t["stop"])
        ouvert = (jours > t["ts"]) & (jours < t["exit_ts"])
        if ouvert.any():
            prix = cours[t["symbole"]].reindex(jours[ouvert], method="ffill").to_numpy()
            v[ouvert] += q * (prix - t["entry"])
        v[jours >= t["exit_ts"]] += q * t["unit"]
    return v


def mesurer(trades: list[dict], cours, s, debut: str, fin: str) -> dict:
    ans = (pd.Timestamp(fin) - pd.Timestamp(debut)).days / 365.25
    pris = prendre(trades)
    v = courbe(pris, cours, debut, fin)
    pertes = drawdown(v)
    gain = float(v[-1] - 100)
    double = prendre([doubler(t, s) for t in trades])
    return {"signaux": len(trades), "pris": len(pris), "gain": gain, "par_an": gain / ans,
            "baisse": pertes, "rapport": gain / ans / pertes if pertes > 0 else float("nan"),
            "gain_double": float(courbe(double, cours, debut, fin)[-1] - 100),
            "moyenne": float(np.mean([t["r"] for t in trades])) if trades else float("nan"),
            "courbe": v}


def texte(nom: str, m: dict) -> str:
    return (f"{nom:28s} signaux={m['signaux']:4d} pris={m['pris']:3d} moy={m['moyenne']:+.3f} R  "
            f"total={m['gain']:+6.1f} $ ({m['par_an']:+.1f} $/an)  baisse={m['baisse']:.1f}  "
            f"gain/baisse={m['rapport']:+.2f}  frais x2={m['gain_double']:+.1f} $")


def main(debut: str, fin: str):
    s = load_settings(env={})
    trades, cours = signaux(debut, fin, s)
    print(texte("cassure seule", mesurer(trades, cours, s, debut, fin)))
    for an in sorted({pd.Timestamp(t["ts"] - 1, unit="s").year for t in trades}):
        d, f = f"{an}-01-01", min(f"{an}-12-31", fin)
        sel = [t for t in trades if pd.Timestamp(t["ts"] - 1, unit="s").year == an]
        print(texte(f"  {an} (pris séparément)", mesurer(sel, cours, s, d, f)))
    for k, v in univers_annuel(range(int(debut[:4]), int(fin[:4]) + 1)).items():
        print(k, " ".join(x.removesuffix("USDT") for x in v))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
