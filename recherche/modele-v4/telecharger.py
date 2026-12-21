"""Étape 1 : données publiques jusqu'au 31 décembre 2024, aucune clé, aucun calcul de stratégie.

    PYTHONPATH=. python recherche/modele-v4/telecharger.py
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd
from research.common import DATA
from research.experiments.univers import EXCLUS

DOSSIER = DATA / "nouvelles"
FIN = "2024-12-31"                     # 2025-2026 n'est jamais téléchargé ici
LISTE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ARCHIVE = "https://data.binance.vision"
CM = "https://community-api.coinmetrics.io/v4"
METRIQUES = ("AdrActCnt", "TxCnt", "CapMVRVCur", "FeeTotNtv", "FlowInExNtv", "FlowOutExNtv",
             "SplyExNtv")


def lire(http, url, **params) -> httpx.Response:
    for essai in range(6):
        try:
            r = http.get(url, params=params or None)
            r.raise_for_status()
            return r
        except httpx.HTTPError:
            if essai == 5:
                raise
            time.sleep(3 * (essai + 1))
    raise AssertionError


def lister(http, prefixe: str, dossiers: bool = False) -> list[str]:
    out, marque = [], ""
    while True:
        t = lire(http, LISTE, delimiter="/", prefix=prefixe, marker=marque).text
        cles = re.findall(r"<Prefix>([^<]+)</Prefix>" if dossiers else r"<Key>([^<]+)</Key>", t)
        out += [c for c in cles if c != prefixe]
        if "<IsTruncated>true</IsTruncated>" not in t:
            return out
        suivant = re.search(r"<NextMarker>([^<]+)</NextMarker>", t)
        marque = suivant.group(1) if suivant else out[-1]


def paires(http) -> list[str]:
    noms = [p.rstrip("/").rsplit("/", 1)[-1] for p in lister(http, "data/spot/monthly/klines/", True)]
    out = []
    for s in noms:
        base = s.removesuffix("USDT")
        if not s.endswith("USDT") or base in EXCLUS or not s.isascii():
            continue
        if base.endswith(("UP", "DOWN", "BULL", "BEAR")) and base not in ("JUP", "SYRUP"):
            continue
        out.append(s)
    return out


def fichier(http, cle: str) -> tuple[str, pd.DataFrame]:
    """Un zip mensuel, comparé à sa somme de contrôle publiée."""
    contenu = lire(http, f"{ARCHIVE}/{cle}").content
    attendu = lire(http, f"{ARCHIVE}/{cle}.CHECKSUM").text.split()[0]
    if hashlib.sha256(contenu).hexdigest() != attendu:
        return "somme fausse", pd.DataFrame()
    with zipfile.ZipFile(io.BytesIO(contenu)) as z:
        d = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])), header=None, dtype=str)
    if not d.iat[0, 0].isdigit():
        d = d.iloc[1:]
    return "vérifié", d


def jusqu_a(cle: str, limite: str) -> bool:
    """Zip daté au plus tard de `limite` (AAAA-MM ou AAAA-MM-JJ) ; un nom sans date est ignoré."""
    motif = r"-(\d{4}-\d{2}-\d{2})\.zip$" if len(limite) == 10 else r"-(\d{4}-\d{2})\.zip$"
    m = re.search(motif, cle)
    return bool(m) and m.group(1) <= limite


def serie(http, ex, symbole: str, genre: str) -> dict[str, int]:
    chemin = DOSSIER / genre / f"{symbole}.csv"
    bilan = {"vérifié": 0, "somme fausse": 0}
    if chemin.exists():
        return bilan
    prefixe = (f"data/spot/monthly/klines/{symbole}/1d/" if genre == "prix"
               else f"data/futures/um/monthly/fundingRate/{symbole}/")
    cles = [k for k in lister(http, prefixe) if jusqu_a(k, FIN[:7])]
    morceaux = []
    for etat, d in ex.map(lambda k: fichier(http, k), cles):
        bilan[etat] += 1
        if len(d):
            morceaux.append(d)
    if not morceaux:
        return bilan
    d = pd.concat(morceaux)
    t = d[0].astype("int64")
    t = t.where(t < 10**14, t // 1000)            # certains fichiers sont en microsecondes
    if genre == "prix":
        out = pd.DataFrame({"ts": t // 1000, "open": d[1], "high": d[2], "low": d[3], "close": d[4],
                            "volume_usdt": d[7]})
    else:
        out = pd.DataFrame({"ts": t / 1000, "taux": d[2]})
    out.drop_duplicates("ts").sort_values("ts").to_csv(chemin, index=False)
    return bilan


def onchain(http) -> None:
    dossier = DOSSIER / "onchain"
    catalogue = {}
    for m in METRIQUES:
        r = lire(http, f"{CM}/catalog-v2/asset-metrics", metrics=m, page_size=10000).json()["data"]
        catalogue[m] = sorted(x["asset"] for x in r)
        time.sleep(1)
    (dossier / "_catalogue.json").write_text(json.dumps(catalogue), encoding="utf-8")
    for m, actifs in catalogue.items():
        chemin = dossier / f"{m}.csv"
        if chemin.exists():
            continue
        lignes = []
        for i in range(0, len(actifs), 30):
            url, params = f"{CM}/timeseries/asset-metrics", {
                "assets": ",".join(actifs[i:i + 30]), "metrics": m, "frequency": "1d",
                "start_time": "2017-01-01", "end_time": FIN, "page_size": 10000}
            while url:
                j = lire(http, url, **params).json()
                lignes += [(x["asset"], x["time"][:10], x.get(m)) for x in j["data"]]
                url, params = j.get("next_page_url"), {}
                time.sleep(0.8)                   # limite de l'API communautaire
        pd.DataFrame(lignes, columns=["actif", "jour", "valeur"]).to_csv(chemin, index=False)
        print(f"{m} : {len(actifs)} actifs, {len(lignes)} lignes", flush=True)


def main():
    for nom in ("prix", "funding", "onchain"):
        (DOSSIER / nom).mkdir(parents=True, exist_ok=True)
    bilan = {"vérifié": 0, "somme fausse": 0}
    with httpx.Client(timeout=60) as http, ThreadPoolExecutor(24) as ex:
        onchain(http)
        symboles = paires(http)
        perpetuels = {p.rstrip("/").rsplit("/", 1)[-1]
                      for p in lister(http, "data/futures/um/monthly/fundingRate/", True)}
        fut = [n for s in symboles for n in (s, f"1000{s}") if n in perpetuels]
        print(f"{len(symboles)} paires au comptant, {len(fut)} perpétuels", flush=True)
        for genre, noms in (("prix", symboles), ("funding", fut)):
            for i, s in enumerate(noms):
                for k, v in serie(http, ex, s, genre).items():
                    bilan[k] += v
                if i % 100 == 99:
                    print(f"{genre} : {i + 1}/{len(noms)}", flush=True)
    (DOSSIER / "_sommes.json").write_text(json.dumps(bilan), encoding="utf-8")
    print("sommes de contrôle :", bilan)


if __name__ == "__main__":
    main()
