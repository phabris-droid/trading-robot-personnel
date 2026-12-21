"""Étape 1 : contrats à terme (bougies d'un jour, intérêt ouvert et ratios), délistés compris, jusqu'au
31 décembre 2024, sommes de contrôle vérifiées. Données publiques, aucune clé.

    PYTHONPATH=. python recherche/modele-v4/telecharger_contrats.py
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd
from telecharger import DOSSIER, FIN, fichier, jusqu_a, lire, lister, paires

# dernière mesure retenue chaque jour : 23 h UTC, donc connue à la décision de 00 h
HEURE_LIMITE = pd.Timedelta(hours=23)


def resumer_jour(d: pd.DataFrame) -> dict | None:
    """Une ligne par jour : dernière mesure à 23 h au plus tard, ratio des preneurs moyen."""
    d = d.copy()
    d.columns = ["instant", "symbole", "oi", "oi_usdt", "gros_comptes", "gros_positions", "comptes",
                 "preneurs"][:d.shape[1]]
    t = pd.to_datetime(d["instant"])
    d = d[t - t.iloc[0].normalize() <= HEURE_LIMITE]
    if not len(d):
        return None
    dernier = d.sort_values("instant").iloc[-1]
    return {"jour": dernier["instant"][:10], "oi": dernier["oi"], "gros_positions": dernier["gros_positions"],
            "comptes": dernier["comptes"],
            "preneurs": pd.to_numeric(d["preneurs"], errors="coerce").mean()}


def metriques(http, ex, symbole: str) -> dict[str, int]:
    chemin = DOSSIER / "metriques" / f"{symbole}.csv"
    bilan = {"vérifié": 0, "somme fausse": 0}
    if chemin.exists():
        return bilan
    cles = [k for k in lister(http, f"data/futures/um/daily/metrics/{symbole}/") if jusqu_a(k, FIN)]
    lignes = []
    for etat, d in ex.map(lambda k: fichier(http, k), cles):
        bilan[etat] += 1
        if len(d) and (ligne := resumer_jour(d)):
            lignes.append(ligne)
    if lignes:
        pd.DataFrame(lignes).sort_values("jour").to_csv(chemin, index=False)
    return bilan


def bougies(http, ex, symbole: str) -> dict[str, int]:
    chemin = DOSSIER / "perp" / f"{symbole}.csv"
    bilan = {"vérifié": 0, "somme fausse": 0}
    if chemin.exists():
        return bilan
    cles = [k for k in lister(http, f"data/futures/um/monthly/klines/{symbole}/1d/")
            if jusqu_a(k, FIN[:7])]
    morceaux = []
    for etat, d in ex.map(lambda k: fichier(http, k), cles):
        bilan[etat] += 1
        if len(d):
            morceaux.append(d)
    if morceaux:
        d = pd.concat(morceaux)
        t = d[0].astype("int64")
        out = pd.DataFrame({"ts": t.where(t < 10**14, t // 1000) // 1000, "close": d[4],
                            "volume_usdt": d[7]})
        out.drop_duplicates("ts").sort_values("ts").to_csv(chemin, index=False)
    return bilan


def main():
    for nom in ("perp", "metriques"):
        (DOSSIER / nom).mkdir(parents=True, exist_ok=True)
    bilan = {"vérifié": 0, "somme fausse": 0}
    with httpx.Client(timeout=60, limits=httpx.Limits(max_connections=64)) as http, \
            ThreadPoolExecutor(48) as ex:
        lire(http, "https://data.binance.vision")
        perpetuels = {p.rstrip("/").rsplit("/", 1)[-1]
                      for p in lister(http, "data/futures/um/monthly/klines/", True)}
        noms = [n for s in paires(http) for n in (s, f"1000{s}") if n in perpetuels]
        print(f"{len(noms)} perpétuels", flush=True)
        for genre, fonction in (("bougies", bougies), ("metriques", metriques)):
            for i, s in enumerate(noms):
                for k, v in fonction(http, ex, s).items():
                    bilan[k] += v
                if i % 25 == 24:
                    print(f"{genre} : {i + 1}/{len(noms)} {bilan}", flush=True)
    (DOSSIER / "_sommes_contrats.json").write_text(json.dumps(bilan), encoding="utf-8")
    print("sommes de contrôle :", bilan)


if __name__ == "__main__":
    main()
