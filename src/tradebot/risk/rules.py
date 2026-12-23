"""Règles automatiques de pause (décision D2 du propriétaire, 30 nov. 2026).

Principes NON négociables :
- les règles n'utilisent QUE la pause des entrées ; elles ne ferment ni ne vendent jamais
  rien, ne touchent ni aux stops chez la plateforme ni au stop suiveur ;
- elles ne déclenchent JAMAIS l'arrêt d'urgence (elles peuvent seulement le recommander) ;
- chaque pause a une origine. Seules les origines « règle 1 » et « règle 2 » se lèvent
  automatiquement ; une pause manuelle, système, « plancher » ou après un arrêt d'urgence
  ne se lève qu'avec ▶ Reprendre ;
- une entrée n'est permise que si AUCUNE cause n'est active.

Ce module ne contient que des calculs (sans réseau ni journal) : le moteur les applique.
"""
from __future__ import annotations

from collections.abc import Iterable

import pandas as pd

# origines des pauses
MANUELLE = "manuelle"          # ⏸ Pause (tableau de bord, /pause)
URGENCE = "arrêt d'urgence"    # après un arrêt d'urgence : reprise manuelle seulement
SYSTEME = "système"            # ordre incertain, état illisible, position à vérifier…
REGLE1 = "règle 1"             # baisse de 10 % depuis le plus haut
REGLE2 = "règle 2"             # 3 jours de baisse d'affilée
PLANCHER = "plancher"          # baisse de 20 % : reprise manuelle seulement
PERTE_JOUR = "perte du jour"   # perte du jour >= 3 % : reprise automatique le lendemain (UTC)
AUTO_LIFT = frozenset({REGLE1, REGLE2})   # seules causes levées automatiquement
ALL_MARKETS = "*"

TIMEZONE_OFFSET_H = {"Africa/Abidjan": 0, "UTC": 0}   # Abidjan : UTC+0 toute l'année


def make_cause(origin: str, platform: str, market: str, reason: str, ts: float,
               until: float | None = None) -> dict:
    """Cause de pause enregistrée (journal) : origine, cible, raison, début, fin éventuelle."""
    return {"origin": origin, "platform": platform, "market": market, "reason": reason,
            "ts": float(ts), "until": None if until is None else float(until)}


def valid_cause(c: object) -> bool:
    return (isinstance(c, dict) and isinstance(c.get("origin"), str)
            and isinstance(c.get("platform"), str) and isinstance(c.get("market"), str)
            and isinstance(c.get("reason"), str)
            and isinstance(c.get("ts"), (int, float)) and not isinstance(c.get("ts"), bool)
            and (c.get("until") is None or isinstance(c.get("until"), (int, float))))


def matching(causes: Iterable[dict], platform: str, market: str) -> list[dict]:
    """Causes qui bloquent ce marché : même plateforme, ce marché ou tous ses marchés."""
    return [c for c in causes
            if c["platform"] == platform and c["market"] in (market, ALL_MARKETS)]


def has_cause(causes: Iterable[dict], origin: str, platform: str, market: str) -> bool:
    return any(c["origin"] == origin and c["platform"] == platform and c["market"] == market
               for c in causes)


# --- test « baisse arrêtée » --------------------------------------------------------------------

def decline_stopped(df: pd.DataFrame, lookback: int, ma_period: int,
                    slope_candles: int) -> tuple[bool, str]:
    """Bougies 1 h CLÔTURÉES du marché. Baisse arrêtée si les TROIS conditions sont vraies :
    1. aucun nouveau plus bas sur les `lookback` dernières bougies (le plus bas de la fenêtre
       est plus ancien) ;
    2. dernière clôture au-dessus de la moyenne des `ma_period` dernières clôtures ;
    3. cette moyenne ne descend plus : pente sur `slope_candles` bougies >= 0.
    La 3e condition évite de reprendre sur un simple rebond au milieu d'une chute.
    Données insuffisantes -> (False, raison) : on reste en pause (prudence)."""
    need = max(lookback + ma_period, ma_period + slope_candles) + 1
    if df is None or len(df) < need:
        return False, f"données insuffisantes ({0 if df is None else len(df)} bougies)"
    lows = df["low"].astype(float)
    closes = df["close"].astype(float)
    window = lows.iloc[-(lookback + ma_period):]
    recent_low = float(window.iloc[-lookback:].min())
    before_low = float(window.iloc[:-lookback].min())
    ma = closes.rolling(ma_period).mean()
    last_close, last_ma = float(closes.iloc[-1]), float(ma.iloc[-1])
    slope = last_ma - float(ma.iloc[-1 - slope_candles])
    no_new_low = recent_low > before_low
    above = last_close > last_ma
    flat_or_up = slope >= 0
    detail = (f"plus bas des {lookback} dernières bougies {recent_low:.6g} "
              f"({'au-dessus' if no_new_low else 'NOUVEAU plus bas, sous'} {before_low:.6g}) ; "
              f"clôture {last_close:.6g} {'au-dessus' if above else 'sous'} la moyenne "
              f"{ma_period} ({last_ma:.6g}) ; pente de la moyenne {slope:+.6g} "
              f"({'stable ou montante' if flat_or_up else 'descendante'})")
    return no_new_low and above and flat_or_up, detail


# --- règle 2 : jours de baisse d'affilée --------------------------------------------------------

def daily_closes(df: pd.DataFrame, now: float, offset_h: int = 0) -> list[tuple[str, float]]:
    """Clôtures journalières des jours TERMINÉS (heure locale = UTC + offset_h) à partir de
    bougies 1 h : clôture du jour = clôture de la dernière bougie du jour. Les jours sans
    cotation (week-end du forex) n'apparaissent pas."""
    if df is None or not len(df):
        return []
    shift = offset_h * 3600
    days = pd.to_datetime((df["close_ts"].astype("int64") - 1 + shift), unit="s", utc=True) \
        .dt.strftime("%Y-%m-%d")
    today = pd.to_datetime(int(now) + shift, unit="s", utc=True).strftime("%Y-%m-%d")
    out: list[tuple[str, float]] = []
    for day, close in zip(days, df["close"].astype(float), strict=True):
        if day >= today:
            continue                       # jour en cours : pas encore de clôture
        if out and out[-1][0] == day:
            out[-1] = (day, close)
        else:
            out.append((day, close))
    return out


def equity_daily_closes(points: Iterable[dict], now: float,
                        offset_h: int = 0) -> list[tuple[str, float]]:
    """Clôtures journalières du solde (dernier point enregistré de chaque jour terminé)."""
    shift = offset_h * 3600
    today = pd.to_datetime(int(now) + shift, unit="s", utc=True).strftime("%Y-%m-%d")
    out: list[tuple[str, float]] = []
    for p in points:
        day = pd.to_datetime(int(p["ts"]) + shift, unit="s", utc=True).strftime("%Y-%m-%d")
        if day >= today:
            continue
        if out and out[-1][0] == day:
            out[-1] = (day, float(p["value"]))
        else:
            out.append((day, float(p["value"])))
    return out


def down_streak(closes: list[tuple[str, float]]) -> int:
    """Nombre de clôtures journalières consécutives en baisse à la fin de la série
    (clôture du jour < clôture de la veille)."""
    n = 0
    for (_, prev), (_, cur) in zip(reversed(closes[:-1]), reversed(closes[1:]), strict=True):
        if cur < prev:
            n += 1
        else:
            break
    return n


# --- règle 3 : hausse ------------------------------------------------------------------------

def gain_pct(side: str, entry: float, price: float) -> float:
    """Gain de la position en % du prix d'entrée (vente : le prix baisse)."""
    if entry <= 0:
        return 0.0
    move = (price - entry) if side == "buy" else (entry - price)
    return move / entry * 100
