"""Puissance statistique de la piste « cassure en 1 jour » : combien de trades faut-il pour la
distinguer de zéro ? Lecture seule, aucune modification.

    python -m research.experiments.puissance
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from research import simulation as rc
from research.experiments import confirmation as cf


def main():
    chemins = [c for c in sorted((rc.DATA / "plus").glob("*.csv"))
               if c.stem not in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]
    with ProcessPoolExecutor(11) as ex:
        res = list(ex.map(cf.calculer, [(c, False) for c in chemins]))
    end = max(e for _, _, e in res)
    vrai = [g for _, tr, _ in res for g in tr if g["ts"] >= end - 4 * rc.YEAR]
    r = np.array([g["r"] for g in vrai])
    n, m, sd = len(r), r.mean(), r.std(ddof=1)
    par_an = n / 4
    print(f"trades {n}, par an {par_an:.0f}, moyenne {m:+.3f} R, écart-type {sd:.2f} R, "
          f"erreur type {sd / n ** 0.5:.3f} R, t = {m / (sd / n ** 0.5):.2f}")
    print(f"réussite {100 * (r > 0).mean():.0f} %, gain moyen des gagnants {r[r > 0].mean():+.2f} R, "
          f"perte moyenne des perdants {r[r <= 0].mean():+.2f} R, meilleur {r.max():+.1f} R, pire {r.min():+.1f} R")
    top = np.sort(r)[::-1]
    print(f"sans les 10 meilleurs trades : {r[np.argsort(r)[:-10]].mean():+.3f} R ; "
          f"les 10 meilleurs pèsent {top[:10].sum() / r.sum() * 100:.0f} % du gain total")
    for effet in (0.09, 0.05):
        # test unilatéral à 5 % (z=1.645), puissance 80 % (z=0.84)
        besoin = ((1.645 + 0.84) * sd / effet) ** 2
        print(f"pour détecter {effet:+.2f} R avec 80 % de chances : {besoin:.0f} trades "
              f"= {besoin / par_an:.0f} ans au rythme des 13 cryptos, "
              f"{besoin / (par_an * 3 / 13):.0f} ans avec seulement BTC, ETH, SOL")
    mois = {}
    for g in vrai:
        mois.setdefault(int(g["ts"] // (30.44 * 86_400)), []).append(g["r"])
    sommes = np.array([sum(v) for v in mois.values()])
    print(f"mois avec trades : {len(sommes)}, mois positifs : {(sommes > 0).sum()}, "
          f"trades par mois (médiane) : {np.median([len(v) for v in mois.values()]):.0f}")
    print("erreur type après 6 mois sur BTC+ETH+SOL (~15 trades) : "
          f"{sd / 15 ** 0.5:.2f} R (à comparer à l'effet cherché de +0.09 R)")


if __name__ == "__main__":
    main()
