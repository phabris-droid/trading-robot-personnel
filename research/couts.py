"""Coût d'un trade en multiples du risque (R). Hypothèses détaillées dans COUTS.md."""
from __future__ import annotations


def cout_en_r(g: dict, s) -> float:
    """Coût (frais aller-retour, spread, glissement du stop, financement) en R, pour un trade
    rejoué `g` (dict de simulation.signaux) avec les réglages `s` (tradebot.settings)."""
    c = s.costs.of(g["platform"])
    heures = (g["exit_ts"] - g["ts"]) / 3600
    extra = g["entry"] * (2 * c.fee_pct + c.spread_pct + c.stop_slippage_pct
                          + c.financing_daily_pct * heures / 24) / 100
    return extra / abs(g["entry"] - g["stop"])


def doubler(g: dict, s) -> dict:
    """Le même trade avec des frais ajoutés une seconde fois : test de robustesse aux coûts.
    (La part déjà comptée dans `g` reste : le coût total devient environ le double.)"""
    c = s.costs.of(g["platform"])
    heures = (g["exit_ts"] - g["ts"]) / 3600
    extra = g["entry"] * (2 * c.fee_pct + c.spread_pct + c.stop_slippage_pct
                          + c.financing_daily_pct * heures / 24) / 100
    return dict(g, unit=g["unit"] - extra, r=g["r"] - extra / abs(g["entry"] - g["stop"]))
