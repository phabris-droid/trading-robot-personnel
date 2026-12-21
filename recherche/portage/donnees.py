"""Financement et prix des perpétuels (data.binance.vision, délistés compris), mois par mois, pour les
seuls symboles et mois utiles. Données publiques, aucune clé."""
from __future__ import annotations

import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import httpx
import pandas as pd
from research.common import DATA
from research.experiments.univers import DOSSIER as UNIVERS
from research.experiments.univers import EXCLUS

DOSSIER = DATA / "portage"
BASE = "https://data.binance.vision/data/futures/um/monthly"
LARGEUR = 20          # les 20 paires les plus échangées (volume comptant des 30 derniers jours)


def comptant(fin: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(clôtures, volumes en USDT) au comptant, jamais au-delà de `fin`."""
    cours, volume = {}, {}
    for f in UNIVERS.glob("*.csv"):
        if f.stem.removesuffix("USDT") in EXCLUS:
            continue
        d = pd.read_csv(f)
        d.index = pd.to_datetime(d["ts"], unit="s")
        d = d.loc["2019-10-01":fin]
        if len(d):
            cours[f.stem], volume[f.stem] = d["close"], d["volume_usdt"]
    return pd.DataFrame(cours).sort_index(), pd.DataFrame(volume).sort_index()


def classement(volume: pd.DataFrame) -> pd.DataFrame:
    """Vrai si la paire est parmi les plus échangées ce jour-là (30 jours jusqu'au jour compris)."""
    v = volume.rolling(30, min_periods=20).sum()
    return v.rank(axis=1, ascending=False) <= LARGEUR


def _fichier(http, chemin, url: str) -> None:
    if chemin.exists():
        return
    for essai in range(5):
        try:
            r = http.get(url)
            if r.status_code == 404:
                chemin.write_text("", encoding="utf-8")
                return
            r.raise_for_status()
            break
        except httpx.HTTPError:
            if essai == 4:
                raise
            time.sleep(2 * (essai + 1))
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        chemin.write_bytes(z.read(z.namelist()[0]))


def telecharger(debut: str, fin: str) -> list[str]:
    """Télécharge les mois de [debut, fin] où une paire est dans le classement (et ses voisins)."""
    _, volume = comptant(fin)
    tete = classement(volume).loc[debut:fin]
    par_mois = tete.groupby(tete.index.to_period("M")).any()
    voisins = par_mois | par_mois.shift(1, fill_value=False) | par_mois.shift(-1, fill_value=False)
    voisins |= pd.DataFrame(dict.fromkeys(("BTCUSDT", "ETHUSDT"), voisins.index >= voisins.index[0]),
                            index=voisins.index).reindex(columns=voisins.columns, fill_value=False)
    taches = []
    for s in voisins.columns:
        for mois in voisins.index[voisins[s]]:
            taches.append((DOSSIER / "funding" / f"{s}-{mois}.csv",
                           f"{BASE}/fundingRate/{s}/{s}-fundingRate-{mois}.zip"))
            taches.append((DOSSIER / "perp" / f"{s}-{mois}.csv",
                           f"{BASE}/klines/{s}/1d/{s}-1d-{mois}.zip"))
    for nom in ("funding", "perp"):
        (DOSSIER / nom).mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60) as http, ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda t: _fichier(http, *t), taches))
    print(f"{len(taches)} fichiers demandés ({debut} -> {fin})")
    return list(voisins.columns[voisins.any()])


def _lire(chemin) -> pd.DataFrame | None:
    if not chemin.stat().st_size:
        return None
    d = pd.read_csv(chemin, header=None)
    return d.iloc[1:] if isinstance(d.iat[0, 0], str) and not d.iat[0, 0].isdigit() else d


def perpetuels(fin: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(clôtures, plus hauts, financement cumulé par jour) des perpétuels, jamais au-delà de `fin`."""
    clot, haut, taux = {}, {}, {}
    for f in sorted((DOSSIER / "perp").glob("*.csv")):
        d = _lire(f)
        if d is None:
            continue
        jours = pd.to_datetime(d[0].astype("int64"), unit="ms")
        s = f.stem.rsplit("-", 2)[0]
        clot.setdefault(s, []).append(pd.Series(d[4].astype(float).values, index=jours))
        haut.setdefault(s, []).append(pd.Series(d[2].astype(float).values, index=jours))
    for f in sorted((DOSSIER / "funding").glob("*.csv")):
        d = _lire(f)
        if d is None:
            continue
        # le règlement de 00:00 appartient à la journée qui vient de finir
        jours = (pd.to_datetime(d[0].astype("int64"), unit="ms") - pd.Timedelta("1min")).dt.floor("D")
        s = f.stem.rsplit("-", 2)[0]
        taux.setdefault(s, []).append(pd.Series(d[2].astype(float).values, index=jours))

    def table(x, somme=False):
        series = {s: pd.concat(v) for s, v in x.items()}
        series = {s: v.groupby(level=0).sum() if somme else v[~v.index.duplicated()]
                  for s, v in series.items()}
        return pd.DataFrame(series).sort_index().loc[:fin]

    return table(clot), table(haut), table(taux, somme=True)
