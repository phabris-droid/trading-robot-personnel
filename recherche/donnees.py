"""Prix journaliers : 25 fonds cotés (Yahoo Finance) et cryptos Binance (dossier univers). Prix publics,
aucune clé. Les données mises de côté sont COUPÉES au chargement, sauf pour le test final.

    python -m recherche.donnees        # télécharge les fonds (les cryptos : research.experiments.univers)
"""
from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pandas as pd
from research.common import DATA
from research.experiments.univers import DOSSIER as UNIVERS
from research.experiments.univers import EXCLUS

FONDS = {
    "actions": "SPY QQQ IWM EFA EEM EWJ".split(),
    "obligations": "TLT IEF LQD HYG TIP".split(),
    "matières premières": "GLD SLV DBC USO UNG DBA CPER".split(),
    "devises": "FXE FXB FXY FXA FXC FXF".split(),
    "immobilier": ["VNQ"],
}
DOSSIER = DATA / "tendance"
DEBUT = "2007-01-01"
FIN_CONSTRUCTION = "2024-12-21"       # au-delà : mis de côté (HYPOTHESE.md §5)
FIN = "2026-12-20"                    # dernière journée complète


def telecharger() -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    p1 = int(datetime(2007, 1, 1, tzinfo=UTC).timestamp())
    p2 = int(datetime(2026, 12, 21, tzinfo=UTC).timestamp())
    with httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, timeout=60) as http:
        for s in [x for v in FONDS.values() for x in v]:
            r = http.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                         params={"period1": p1, "period2": p2, "interval": "1d"})
            r.raise_for_status()
            d = r.json()["chart"]["result"][0]
            jours = pd.to_datetime(d["timestamp"], unit="s").normalize()
            serie = pd.Series(d["indicators"]["adjclose"][0]["adjclose"], index=jours, name="close")
            serie.dropna().rename_axis("jour").to_csv(DOSSIER / f"{s}.csv")
            print(s, len(serie), serie.index[0].date(), serie.index[-1].date())


def sans_cotations_fausses(s: pd.Series, seuil: float = 0.20) -> pd.Series:
    """Retire une cotation isolée : écart de plus de `seuil` annulé à moins de 5 % près le lendemain
    (CPER, décembre 2014 et février 2015)."""
    r = s.pct_change()
    fausse = (r.abs() > seuil) & (((1 + r) * (1 + r.shift(-1)) - 1).abs() < 0.05)
    return s[~fausse]


def charger(final: bool = False):
    """(prix aux séances de New York, appartenance, volumes des cryptos). Sans `final`, rien après
    FIN_CONSTRUCTION n'est lu."""
    fin = pd.Timestamp(FIN if final else FIN_CONSTRUCTION)
    fonds = {s: sans_cotations_fausses(
        pd.read_csv(DOSSIER / f"{s}.csv", index_col="jour", parse_dates=True)["close"])
             for v in FONDS.values() for s in v}
    prix = pd.DataFrame(fonds).loc[DEBUT:fin]
    jours = pd.DatetimeIndex(fonds["SPY"].loc[DEBUT:fin].index)
    prix = prix.reindex(jours).ffill(limit=2)      # un jour sans cotation : dernier prix connu

    cours, volume = {}, {}
    for f in UNIVERS.glob("*.csv"):
        if f.stem.removesuffix("USDT") in EXCLUS:
            continue
        d = pd.read_csv(f)
        d.index = pd.to_datetime(d["ts"], unit="s")
        d = d[d.index <= fin]
        if len(d):
            cours[f.stem] = d["close"]
            volume[f.stem] = d.groupby(d.index.year)["volume_usdt"].sum()
    vol = pd.DataFrame(volume)
    membres = {an: list(vol.loc[an - 1].dropna().nlargest(5).index)
               for an in sorted(set(jours.year)) if an - 1 in vol.index}
    utiles = sorted({s for v in membres.values() for s in v})
    cryptos = pd.DataFrame({s: cours[s].reindex(jours) for s in utiles}, index=jours)
    prix = pd.concat([prix, cryptos], axis=1)
    appartient = pd.DataFrame(True, index=jours, columns=prix.columns)
    for s in utiles:
        appartient[s] = [s in membres.get(j.year, []) for j in jours]
    return prix, appartient, utiles


if __name__ == "__main__":
    telecharger()
