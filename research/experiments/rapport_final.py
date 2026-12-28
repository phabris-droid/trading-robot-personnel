"""Chiffres du rapport final (research/RAPPORT_FINAL.md) pour la seule piste restée debout :
la cassure en 1 jour sur les 13 cryptos de confirmation. Rien de nouveau n'est testé ici."""
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from research import registre, stats
from research import simulation as rc
from research.experiments.confirmation import calculer


def main():
    chemins = [c for c in sorted((rc.DATA / "plus").glob("*.csv"))
               if c.stem not in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(calculer, [(c, False) for c in chemins]))
    end = max(e for _, _, e in res)
    trades = [g for _, tr, _ in res for g in tr if g["ts"] >= end - 4 * rc.YEAR]
    r = np.array([g["r"] for g in trades])
    mois = [int(g["ts"] // (30.44 * 86_400)) for g in trades]
    n_var = registre.nombre_de_variantes()

    bas, haut = stats.intervalle_confiance(r)
    p_blocs = stats.chance_par_blocs(r, mois)
    # intervalle par blocs de mois (plus honnête : les cryptos montent ensemble)
    cles = np.unique(mois)
    sommes = np.array([r[np.array(mois) == k].sum() for k in cles])
    nombres = np.array([(np.array(mois) == k).sum() for k in cles])
    tirage = np.random.default_rng(1).integers(0, len(cles), (50_000, len(cles)))
    m = sommes[tirage].sum(axis=1) / nombres[tirage].sum(axis=1)
    print(f"trades {len(r)}, moyenne {r.mean():+.3f} R, t = {stats.stat_t(r):.2f}")
    print(f"IC 95 % (trades indépendants) : [{bas:+.3f} ; {haut:+.3f}] R")
    print(f"IC 95 % (blocs de mois)       : [{np.percentile(m, 2.5):+.3f} ; {np.percentile(m, 97.5):+.3f}] R")
    print(f"chance de hasard (blocs) : {p_blocs:.3f}")
    print(f"variantes testées au total : {n_var}")
    print(f"p corrigée (Šidák, {n_var} essais) : {stats.p_corrigee(p_blocs, n_var):.4f}")
    print(f"p corrigée avec les seuls 3 essais de la piste : {stats.p_corrigee(p_blocs, 3):.3f}")
    print(f"seuil de p à exiger pour {n_var} essais : {stats.seuil_corrige(0.05, n_var):.5f}")
    print(f"sans les 10 meilleurs : {stats.sans_les_meilleurs(r, 10):+.3f} R ; "
          f"part des 10 meilleurs : {100 * stats.part_des_meilleurs(r, 10):.0f} %")
    for effet in (0.09, 0.05):
        print(f"trades pour détecter {effet} R : {stats.trades_necessaires(float(r.std(ddof=1)), effet)}")


if __name__ == "__main__":
    main()
