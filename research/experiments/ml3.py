"""Apprentissage automatique, version complète. Pour chacune des 4 années de test, 6 méthodes (arbres
boostés, forêt aléatoire, arbres extrêmes, régression linéaire, réseau de neurones, classement
gagnant/perdant) x 3 niveaux de sélectivité (20 %, 40 %, 60 % des signaux gardés) sont entraînées
sur le passé ; la meilleure est choisie sur l'année PRÉCÉDENTE (jamais sur l'année de test) ; si
même la meilleure y perd, le robot s'abstient. Puis les mêmes 5 critères que preuve.py."""
import pickle
from concurrent.futures import ProcessPoolExecutor

from research import simulation as rc
import numpy as np
from sklearn.ensemble import (ExtraTreesRegressor, HistGradientBoostingClassifier,
                              HistGradientBoostingRegressor, RandomForestRegressor)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from tradebot.settings import load_settings

from research.experiments.diagnostic import CACHE
from research.experiments.entrainement2 import PIECES, PLUS, signaux_plus
from research.couts import doubler

QUANTILES = (0.2, 0.4, 0.6)


def modeles():
    imp = lambda m: make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), m)  # noqa: E731
    return {
        "boost_prudent": (HistGradientBoostingRegressor(max_depth=3, learning_rate=0.03, max_iter=150,
                                                        min_samples_leaf=100, random_state=1), False),
        "boost_profond": (HistGradientBoostingRegressor(max_depth=6, learning_rate=0.05, max_iter=200,
                                                        min_samples_leaf=300, l2_regularization=5.0,
                                                        random_state=1), False),
        "foret": (make_pipeline(SimpleImputer(strategy="median"),
                                RandomForestRegressor(120, max_depth=8, min_samples_leaf=200,
                                                      n_jobs=1, random_state=1)), False),
        "arbres_extremes": (make_pipeline(SimpleImputer(strategy="median"),
                                          ExtraTreesRegressor(120, max_depth=10, min_samples_leaf=200,
                                                              n_jobs=1, random_state=1)), False),
        "lineaire": (imp(Ridge(alpha=100.0)), False),
        "reseau": (imp(MLPRegressor(hidden_layer_sizes=(32, 16), alpha=1e-2, early_stopping=True, max_iter=60,
                                    random_state=1)), False),
        "gagnant_perdant": (HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05,
                                                           max_iter=150, min_samples_leaf=200,
                                                           random_state=1), True),
    }


def note(modele, classement, X):
    return modele.predict_proba(X)[:, 1] if classement else modele.predict(X)


def signaux_extras(args):
    piece, name = args
    garde = CACHE / f"plus_{piece}_{name}.pkl"
    if garde.exists():
        return pickle.loads(garde.read_bytes())      # fichier écrit par ce script
    out = signaux_plus((PLUS / f"{piece}USDT.csv", name))
    for g in out:
        g["coin"] = piece
    garde.write_bytes(pickle.dumps(out))
    return out


def annee(args):
    debut, fin, tous, robot = args
    val = debut - rc.YEAR
    train = [g for g in tous if g["exit_ts"] < val]
    X = np.array([g["x"] for g in train])
    y = np.clip([g["r"] for g in train], -2, 3)
    valid = [g for g in robot if val <= g["ts"] < debut]
    Xv = np.array([g["x"] for g in valid])
    choix = (None, 0.0, None, None)                    # (nom, moyenne, seuil, quantile)
    for nom, (m, classement) in modeles().items():
        m.fit(X, (y > 0).astype(int) if classement else y)
        base = note(m, classement, X)
        sv = note(m, classement, Xv)
        for q in QUANTILES:
            seuil = np.quantile(base, 1 - q)
            gardes = [g["r"] for g, p in zip(valid, sv) if p >= seuil]
            if len(gardes) >= 30 and np.mean(gardes) > choix[1]:
                choix = (nom, float(np.mean(gardes)), seuil, q)
    an = [g for g in robot if debut <= g["ts"] < fin]
    if choix[0] is None:
        return debut, fin, [], choix, len(an)
    m, classement = modeles()[choix[0]]
    Xa = np.array([g["x"] for g in tous if g["exit_ts"] < debut])
    ya = np.clip([g["r"] for g in tous if g["exit_ts"] < debut], -2, 3)
    m.fit(Xa, (ya > 0).astype(int) if classement else ya)
    seuil = np.quantile(note(m, classement, Xa), 1 - choix[3])
    avis = note(m, classement, np.array([g["x"] for g in an]))
    return debut, fin, [g for g, p in zip(an, avis) if p >= seuil], choix, len(an)


def main():
    s = load_settings(env={})
    pool = ProcessPoolExecutor(11)
    base = list(pool.map(signaux_calcules, [(i, n) for i in range(len(s.markets)) for n in rc.NAMES]))
    extra = [g for out in pool.map(signaux_extras, [(p, n) for p in PIECES for n in rc.NAMES])
             for g in out]
    tous = [g for out, _ in base for g in out]
    end = max(e for _, e in base)
    debut_base = min(g["ts"] for g in tous if g["platform"] == "binance")
    extra = [g for g in extra if g["exit_ts"] < debut_base or g["coin"] not in ("BTC", "ETH", "SOL")]
    robot = sorted([g for g in tous if any(m.symbol == g["market"] and m.strategy == g["strategy"]
                                           for m in s.markets)], key=lambda g: (g["ts"], g["market"]))
    print(f"apprentissage : {len(tous) + len(extra)} signaux", flush=True)
    fenetres = [(end - k * rc.YEAR, end - (k - 1) * rc.YEAR) for k in range(4, 0, -1)]
    res = list(pool.map(annee, [(d, f, tous + extra, robot) for d, f in fenetres]))
    for (d, f, gardes, choix, n) in res:
        print(f"  année du {d:.0f} : méthode choisie {choix[0]}, gain de validation {choix[1]:+.3f} R, "
              f"garde {len(gardes)}/{n}", flush=True)
    annees = [(d, f, g) for d, f, g, _, _ in res]

    def jouer(nom, transforme):
        clos, gains = [], []
        for d, f, signals in annees:
            equity, c, _ = rc.simuler(transforme(signals), d, f, s)
            clos += c
            gains.append((equity["binance"] - 100, equity["capital"] - 100))
        r = np.array([t["r"] for t in clos])
        if not len(r):
            print(f"{nom}: aucun trade", flush=True)
            return
        nul = np.random.default_rng(1).choice(r - r.mean(), (50_000, len(r))).mean(axis=1)
        print(f"{nom}: {len(r)} trades, R moyen {r.mean():+.3f}, chance {(nul >= r.mean()).mean():.3f}, "
              f"total $ {sum(a + b for a, b in gains):+.1f}, Binance {sum(a for a, _ in gains):+.1f}, "
              f"par année (Binance+Capital) {[round(a + b, 1) for a, b in gains]}", flush=True)

    jouer("NORMAL", lambda x: x)
    jouer("FRAIS DOUBLES", lambda x: [doubler(g, s) for g in x])
    jouer("SANS L'OR", lambda x: [g for g in x if g["market"] != "GOLD"])


def signaux_calcules(args):
    index, name = args
    return pickle.loads((CACHE / f"{index}_{name}_1.pkl").read_bytes())[1:]   # (signaux, fin)


if __name__ == "__main__":
    main()
