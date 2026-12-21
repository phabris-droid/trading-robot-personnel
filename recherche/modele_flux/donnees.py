"""Données publiques du modèle (aucune clé). Toute valeur jointe à un signal décidé à l'instant t
est connue avant t : voir les tests."""
from __future__ import annotations

import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
import pandas as pd
from research.common import DATA
from research.experiments.univers import URL

from recherche.financement import filtre
from recherche.portage import donnees as portage

J = 86_400
DOSSIER = DATA / "flux"
METRIQUES = "https://data.binance.vision/data/futures/um/daily/metrics"


def _get(http, url, **params):
    for essai in range(5):
        try:
            r = http.get(url, params=params or None)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r
        except httpx.HTTPError:
            if essai == 4:
                raise
            time.sleep(2 * (essai + 1))
    return None


def bougies(http, symbole: str) -> None:
    """Bougies d'un jour avec le nombre de trades et la part achetée au marché."""
    chemin = DOSSIER / "bougies" / f"{symbole}.csv"
    if chemin.exists():
        return
    lignes, debut = [], 0
    while True:
        lot = _get(http, f"{URL}/klines", symbol=symbole, interval="1d", startTime=debut, limit=1000).json()
        lignes += [[k[0] // 1000, float(k[7]), int(k[8]), float(k[10])] for k in lot]
        if len(lot) < 1000:
            break
        debut = lot[-1][0] + J * 1000
    pd.DataFrame(lignes, columns=["ts", "volume", "trades", "achats"]).to_csv(chemin, index=False)


def flux(d: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par bougie, indexée par sa clôture, avec elle et les précédentes seulement."""
    part = d["achats"] / d["volume"]
    taille = d["volume"] / d["trades"]
    x = pd.DataFrame({
        "achat_1j": part, "achat_7j": part.rolling(7).mean(),
        "achat_ecart": part.rolling(5).mean() - part.rolling(60).mean(),
        "trades": d["trades"].rolling(5).mean() / d["trades"].rolling(60).mean(),
        "taille_trade": taille.rolling(5).mean() / taille.rolling(60).mean(),
    })
    x.index = d["ts"] + J
    return x.replace([np.inf, -np.inf], np.nan)


def metrique(http, symbole: str, jour: int) -> None:
    """Dernière mesure du jour UTC qui commence à `jour` (positions ouvertes et ratios)."""
    date = pd.Timestamp(jour, unit="s").strftime("%Y-%m-%d")
    chemin = DOSSIER / "metriques" / f"{symbole}-{date}.csv"
    if chemin.exists():
        return
    for nom in (symbole, f"1000{symbole}"):
        r = _get(http, f"{METRIQUES}/{nom}/{nom}-metrics-{date}.zip")
        if r is None:
            continue
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            d = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))
        d = d[pd.to_datetime(d["create_time"]) < pd.Timestamp(jour + J, unit="s")]
        if not len(d):
            continue
        d.sort_values("create_time").iloc[[-1]].assign(
            preneurs=d["sum_taker_long_short_vol_ratio"].mean()).to_csv(chemin, index=False)
        return
    chemin.write_text("", encoding="utf-8")


def lire_metrique(symbole: str, jour: int) -> dict:
    chemin = DOSSIER / "metriques" / f"{symbole}-{pd.Timestamp(jour, unit='s'):%Y-%m-%d}.csv"
    if not chemin.exists() or not chemin.stat().st_size:
        return {}
    return pd.read_csv(chemin).iloc[0].to_dict()


def positions(symbole: str, ts: int) -> dict:
    """Positions ouvertes et ratios à la veille de la décision `ts` (et 7 jours avant)."""
    a, b = lire_metrique(symbole, ts - J), lire_metrique(symbole, ts - 8 * J)
    if not a:
        return {}
    avant = b.get("sum_open_interest", np.nan)
    return {"oi_7j": a["sum_open_interest"] / avant - 1 if avant and avant > 0 else np.nan,
            "ratio_gros": a["sum_toptrader_long_short_ratio"], "ratio_tous": a["count_long_short_ratio"],
            "ratio_preneurs": a["preneurs"]}


def humeur(http) -> pd.DataFrame:
    """Peur/avidité et stablecoins, indexés par leur date (00:00 UTC)."""
    chemin = DOSSIER / "humeur.csv"
    if not chemin.exists():
        f = _get(http, "https://api.alternative.me/fng/", limit=0).json()["data"]
        peur = pd.Series({int(x["timestamp"]): float(x["value"]) for x in f}).sort_index()
        s = _get(http, "https://stablecoins.llama.fi/stablecoincharts/all").json()
        stables = pd.Series({int(x["date"]): float(x["totalCirculating"]["peggedUSD"]) for x in s}).sort_index()
        pd.DataFrame({"peur": peur, "stables": stables}).to_csv(chemin, index_label="ts")
    return pd.read_csv(chemin).set_index("ts")


def humeur_a(h: pd.DataFrame, ts: int) -> dict:
    """Valeurs datées d'au moins un jour avant la décision."""
    peur = h["peur"].loc[:ts - J].dropna()
    st = h["stables"].loc[:ts - J].dropna()
    out = {}
    if len(peur) >= 8:
        out["peur"] = peur.iloc[-1]
        out["peur_7j"] = peur.iloc[-1] - peur.iloc[-8]
    if len(st) >= 31:
        out["stables_30j"] = st.iloc[-1] / st.iloc[-31] - 1
    return out


def telecharger(signaux: list[tuple[str, int]]) -> None:
    """Tout ce qu'il faut pour les signaux (symbole, instant de décision)."""
    for nom in ("bougies", "metriques"):
        (DOSSIER / nom).mkdir(parents=True, exist_ok=True)
    (portage.DOSSIER / "funding").mkdir(parents=True, exist_ok=True)
    symboles = sorted({s for s, _ in signaux} | {"BTCUSDT"})
    mois = set()
    for s, t in [*signaux, *(("BTCUSDT", t) for _, t in signaux)]:
        m = pd.Timestamp(t - 1, unit="s").to_period("M")
        for periode in (m - 1, m):
            if pd.Period("2020-01", "M") <= periode <= pd.Period("2026-11", "M"):
                mois.add((s, periode))
    jours = {(s, t - k * J) for s, t in signaux for k in (1, 8)}
    jours = {(s, j) for s, j in jours if j >= pd.Timestamp("2020-09-01").timestamp()}
    with httpx.Client(timeout=60) as http, ThreadPoolExecutor(16) as ex:
        list(ex.map(lambda s: bougies(http, s), symboles))
        print(f"flux d'ordres : {len(symboles)} paires", flush=True)
        taches = [(portage.DOSSIER / "funding" / f"{n}-{m}.csv",
                   f"{portage.BASE}/fundingRate/{n}/{n}-fundingRate-{m}.zip")
                  for s, m in sorted(mois) for n in (s, f"1000{s}")]
        list(ex.map(lambda t: portage._fichier(http, *t), taches))
        print(f"financement : {len(taches)} fichiers", flush=True)
        list(ex.map(lambda t: metrique(http, *t), sorted(jours)))
        print(f"positions ouvertes : {len(jours)} jours", flush=True)
        humeur(http)


def financement(taux: dict, symbole: str, ts: int) -> float:
    if symbole not in taux:
        taux[symbole] = filtre.reglements(symbole)
    return filtre.moyen_par_jour(taux[symbole], ts)
