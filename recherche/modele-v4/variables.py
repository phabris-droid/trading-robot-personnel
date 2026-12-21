"""Les 14 variables du modèle v4 (PLAN.md §4), calculées avec ce que l'on savait à l'instant `t`
(00:00 UTC, clôture du jour D). Aucune valeur publiée après `t` n'est lue (voir decalage.py).

Les séries sont indexées par le DÉBUT UTC du jour, en secondes.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from decalage import J, RETARD_JOURS

RACINE = Path(__file__).resolve().parents[3] / "donnees_5_ans" / "nouvelles"
NOMS = ["fin_crypto_7j", "fin_marche_7j", "oi_var_7j", "base_3j", "preneurs_3j", "flux_btc_eth_7j",
        "mvrv_crypto", "mvrv_btc", "activite_7j_90j", "atr_sur_cloture", "atr_sur_moyenne",
        "tendance_200j", "force_cassure", "tendance_btc"]
NAN = float("nan")


def _jour_en_secondes(jours: pd.Series) -> np.ndarray:
    return ((pd.to_datetime(jours) - pd.Timestamp("1970-01-01")) // pd.Timedelta("1s")).to_numpy()


def _tronque(serie: pd.Series | None, dernier: int) -> pd.Series:
    return serie.loc[:dernier] if serie is not None else pd.Series(dtype=float)


class Donnees:
    """Séries brutes (sans décalage) ; `retard_onchain` = jours de décalage de l'on-chain
    (1 = plan ; 3 = test de fuite du critère 8)."""

    def __init__(self, financement: dict, perp: dict, metriques: dict, onchain: dict,
                 retard_onchain: int = RETARD_JOURS["onchain"]):
        self.financement, self.perp, self.metriques, self.onchain = financement, perp, metriques, onchain
        self.retard = {**RETARD_JOURS, "onchain": retard_onchain}

    @classmethod
    def depuis_disque(cls, retard_onchain: int = RETARD_JOURS["onchain"]) -> Donnees:
        fin = {f.stem: pd.read_csv(f).set_index("ts")["taux"].sort_index()
               for f in (RACINE / "funding").glob("*.csv")}
        perp = {f.stem: pd.read_csv(f).set_index("ts")["close"].sort_index()
                for f in (RACINE / "perp").glob("*.csv")}
        met = {}
        for f in (RACINE / "metriques").glob("*.csv"):
            d = pd.read_csv(f)
            d.index = _jour_en_secondes(d["jour"])
            met[f.stem] = d.drop(columns="jour").sort_index()
        onchain = {}
        for f in RACINE.joinpath("onchain").glob("*.csv"):
            d = pd.read_csv(f)
            d["ts"] = _jour_en_secondes(d["jour"])
            onchain[f.stem] = {a: g.set_index("ts")["valeur"].sort_index() for a, g in d.groupby("actif")}
        return cls(fin, perp, met, onchain, retard_onchain)

    def connu(self, serie, t: int, source: str):
        """Ce qui est connu à `t` pour cette source (même règle que decalage.disponible)."""
        return serie.loc[:t - J * (1 + self.retard[source])]

    # -- noms de contrats --------------------------------------------------------------------
    def contrat(self, sym: str, table: dict) -> tuple[str | None, int]:
        if sym in table:
            return sym, 1
        if f"1000{sym}" in table:
            return f"1000{sym}", 1000
        return None, 1

    # -- variables dérivées ------------------------------------------------------------------
    def fin_7j(self, sym: str, t: int) -> float:
        nom, _ = self.contrat(sym, self.financement)
        if nom is None:
            return NAN
        f = self.financement[nom]
        w = f.loc[(f.index >= t - 7 * J) & (f.index < t)]      # règlements strictement avant t
        return float(w.sum() / 7) if len(w) >= 9 else NAN

    def fin_marche(self, symboles: list[str], t: int) -> float:
        v = [x for x in (self.fin_7j(s, t) for s in symboles) if x == x]
        return float(np.mean(v)) if len(v) >= 3 else NAN

    def _metrique(self, sym: str, t: int) -> pd.DataFrame:
        nom, _ = self.contrat(sym, self.metriques)
        return self.connu(self.metriques[nom], t, "metriques") if nom else pd.DataFrame()

    def oi_var_7j(self, sym: str, t: int) -> float:
        m = self._metrique(sym, t)
        if m.empty or (t - J) not in m.index or (t - 8 * J) not in m.index:
            return NAN
        a, b = m.at[t - J, "oi"], m.at[t - 8 * J, "oi"]
        return float(np.log(a / b)) if a > 0 and b > 0 else NAN

    def preneurs_3j(self, sym: str, t: int) -> float:
        m = self._metrique(sym, t)
        v = m.loc[(m.index >= t - 3 * J), "preneurs"].dropna() if not m.empty else []
        return float(np.mean(v)) if len(v) >= 2 else NAN

    def base_3j(self, sym: str, t: int, spot: pd.Series) -> float:
        nom, facteur = self.contrat(sym, self.perp)
        if nom is None:
            return NAN
        p = self.connu(self.perp[nom], t, "perp")
        p = p.loc[p.index >= t - 3 * J]
        s = self.connu(spot, t, "prix").reindex(p.index)
        b = (p / (facteur * s) - 1).replace([np.inf, -np.inf], np.nan).dropna()
        return float(b.mean()) if len(b) >= 2 else NAN

    def _onchain(self, metrique: str, actif: str, t: int) -> pd.Series:
        return self.connu(self.onchain.get(metrique, {}).get(actif), t, "onchain") \
            if actif in self.onchain.get(metrique, {}) else pd.Series(dtype=float)

    def mvrv(self, actif: str, t: int) -> float:
        s = self._onchain("CapMVRVCur", actif, t)
        if s.empty or s.index[-1] < t - J * (1 + self.retard["onchain"]) - 4 * J or s.iloc[-1] <= 0:
            return NAN
        return float(np.log(s.iloc[-1]))

    def activite(self, actif: str, t: int) -> float:
        s = self._onchain("AdrActCnt", actif, t)
        if s.empty or s.index[-1] < t - J * (1 + self.retard["onchain"]) - 4 * J:
            return NAN
        s = s[s > 0]
        w90, w7 = s.loc[s.index > s.index[-1] - 90 * J] if len(s) else s, None
        if len(w90) < 60:
            return NAN
        w7 = w90.loc[w90.index > w90.index[-1] - 7 * J]
        return float(np.log(w7.mean() / w90.mean())) if len(w7) >= 4 else NAN

    def flux(self, t: int) -> float:
        parts = []
        for actif in ("btc", "eth"):
            e, s_, o = (self._onchain(m, actif, t) for m in ("FlowInExNtv", "FlowOutExNtv", "SplyExNtv"))
            if e.empty or s_.empty or o.empty:
                continue
            net = (e - s_).dropna().loc[lambda x: x.index > e.index[-1] - 7 * J]
            if len(net) >= 5 and o.iloc[-1] > 0:
                parts.append(net.sum() / o.iloc[-1])
        return float(np.mean(parts)) if parts else NAN


def tendance(closes: pd.Series, t: int) -> float:
    """Clôture / moyenne des 200 dernières clôtures connues − 1 (série indexée par début de jour)."""
    c = closes.loc[:t - J]
    return float(c.iloc[-1] / c.iloc[-200:].mean() - 1) if len(c) >= 200 else NAN


def techniques(df: pd.DataFrame, i: int, p: dict, periode_atr: int) -> dict:
    """Variables 10 à 13 de la bougie `i` (jour D) : seules les lignes jusqu'à `i` sont lues."""
    from tradebot.strategies.indicators import atr
    d = df.iloc[:i + 1]
    a = atr(d, periode_atr)
    moyenne = a.rolling(p["atr_mean_period"]).mean()
    haut = d["high"].rolling(p["lookback"]).max().shift()
    c, ai = float(d["close"].iloc[-1]), float(a.iloc[-1])
    return {"atr_sur_cloture": ai / c, "atr_sur_moyenne": ai / float(moyenne.iloc[-1]),
            "tendance_200j": float(c / d["close"].iloc[-200:].mean() - 1) if len(d) >= 200 else NAN,
            "force_cassure": (c - float(haut.iloc[-1])) / ai}


def toutes(donnees: Donnees, sym: str, t: int, spot: pd.Series, techniq: dict, btc: pd.Series,
           univers: list[str]) -> dict:
    """Les 14 variables d'un signal décidé à `t` sur `sym`. `spot`/`btc` : clôtures indexées par
    début de jour (le jour D = t - J est la dernière valeur autorisée)."""
    actif = sym.removesuffix("USDT").lower().removeprefix("1000")
    return {"fin_crypto_7j": donnees.fin_7j(sym, t), "fin_marche_7j": donnees.fin_marche(univers, t),
            "oi_var_7j": donnees.oi_var_7j(sym, t), "base_3j": donnees.base_3j(sym, t, spot),
            "preneurs_3j": donnees.preneurs_3j(sym, t), "flux_btc_eth_7j": donnees.flux(t),
            "mvrv_crypto": donnees.mvrv(actif, t), "mvrv_btc": donnees.mvrv("btc", t),
            "activite_7j_90j": donnees.activite(actif, t), **techniq,
            "tendance_btc": tendance(btc, t)}
