"""Cassure en 1 jour, argent fictif, avec le code du robot (stratégie, conseillers, taille,
disjoncteurs, analyste des risques). Aucune lecture réseau ou disque ici : tout est testable.

Exécutions : entrée à l'OUVERTURE de la bougie suivant le signal (refusée si le signal est vu plus de
`signal_max_age_minutes` après la clôture, comme le robot) ; stop et objectif vérifiés sur les
bougies d'UNE MINUTE, coupures comprises, avec trou de prix et glissement ; sortie de la stratégie à
l'ouverture suivante ; frais, demi-écart et financement de config.yaml.
"""
from __future__ import annotations

from dataclasses import asdict

import pandas as pd
from tradebot.analysts.base import AdvisorContext, run_chain
from tradebot.analysts.financial import FinancialAnalyst
from tradebot.analysts.news_watch import NewsWatch
from tradebot.analysts.risk_analyst import RiskAnalyst
from tradebot.engine import CANDLES
from tradebot.risk.breakers import Breakers, PlatformState
from tradebot.risk.sizing import position_size
from tradebot.strategies import EXITS, REGISTRY

STRATEGIE, JOUR, PLATEFORME = "breakout", 86_400, "binance"
MARCHES = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def etat_initial(maintenant: float) -> dict:
    return {"debut": maintenant, "solde": 100.0, "positions": {}, "fermees": [], "refus": [],
            "vu": {}, "verifie": {}, "historique": [], "disjoncteurs": None, "ouvertes_le": {}}


def _disjoncteurs(etat: dict, s, maintenant: float) -> Breakers:
    br = Breakers(s.risk, clock=lambda: maintenant)
    if etat["disjoncteurs"]:
        br.states[PLATEFORME] = PlatformState(**etat["disjoncteurs"])
    return br


def _lire_capital(etat: dict, s, maintenant: float) -> None:
    br = _disjoncteurs(etat, s, maintenant)
    br.update_equity(PLATEFORME, etat["solde"])
    etat["disjoncteurs"] = asdict(br.states[PLATEFORME])
    etat["historique"] = [p for p in etat["historique"] if p[0] >= maintenant - JOUR]
    etat["historique"].append([maintenant, etat["solde"]])


def _fermer(etat: dict, s, marche: str, prix: float, quand: float, motif: str) -> None:
    """`prix` : prix de marché de la sortie, avant demi-écart."""
    pos = etat["positions"].pop(marche)
    couts = s.costs.of(PLATEFORME)
    sortie = prix * (1 - couts.spread_pct / 200)
    financement = pos["entree"] * couts.financing_daily_pct / 100 * (quand - pos["entree_ts"]) / JOUR
    unite = sortie - pos["entree"] - (pos["entree"] + sortie) * couts.fee_pct / 100 - financement
    pnl = unite * pos["qty"]
    etat["solde"] += pnl
    etat["fermees"].append({**pos, "marche": marche, "sortie": sortie, "sortie_ts": quand,
                            "pnl": pnl, "r": unite / (pos["entree"] - pos["stop_initial"]), "motif": motif})
    _lire_capital(etat, s, quand)


def surveiller(etat: dict, s, marche: str, minutes: pd.DataFrame) -> None:
    """Stop puis objectif, minute par minute (même ordre que le backtest)."""
    pos = etat["positions"].get(marche)
    if pos is None or not len(minutes):
        return
    glisse = s.costs.of(PLATEFORME).stop_slippage_pct / 100
    for ts, ouverture, haut, bas in minutes[["ts", "open", "high", "low"]].itertuples(index=False):
        if ts < pos["entree_ts"]:
            continue
        if bas <= pos["stop"]:                      # trou : exécuté à l'ouverture, pas au stop
            _fermer(etat, s, marche, min(pos["stop"], ouverture) * (1 - glisse), float(ts), "stop")
            return
        if haut >= pos["objectif"]:
            _fermer(etat, s, marche, pos["objectif"], float(ts), "objectif")
            return


def _suivre(etat: dict, s, marche: str, cloture_prix: float) -> None:
    """Stop suiveur du robot (config.yaml), mis à jour à chaque bougie CLOSE, jamais en arrière."""
    pos, regle = etat["positions"][marche], s.risk.trailing_stop
    if not regle.enabled or STRATEGIE not in regle.strategies:
        return
    r = pos["entree"] - pos["stop_initial"]
    pos["meilleur"] = max(pos["meilleur"], cloture_prix)
    if pos["meilleur"] - pos["entree"] >= regle.activate_r * r:
        nouveau = pos["meilleur"] - regle.trail_r * r
        if nouveau - pos["stop"] > 0.1 * r:
            pos["stop"] = nouveau


def _refuser(etat: dict, marche: str, signal_ts: int, raison: str) -> None:
    etat["refus"].append({"marche": marche, "signal_ts": signal_ts, "raison": raison})


def _entrer(etat: dict, s, marche: str, closes: pd.DataFrame, ouverture: float, signal_ts: int,
            maintenant: float) -> None:
    m = next(x for x in s.markets if x.symbol == marche)
    atr_n = s.strategies.atr_period
    fenetre = closes.tail(CANDLES)
    sig = REGISTRY[STRATEGIE](fenetre, s.strategies.params(STRATEGIE), list(m.sides), atr_n)
    if sig is None or sig.side != "buy":
        return
    if maintenant - signal_ts > s.engine.signal_max_age_minutes * 60:
        return _refuser(etat, marche, signal_ts, "signal périmé (essai arrêté à la clôture)")
    couts = s.costs.of(PLATEFORME)
    entree = ouverture * (1 + couts.spread_pct / 200)
    if not sig.stop < entree < sig.target:
        return _refuser(etat, marche, signal_ts, "ouverture hors de la zone stop-objectif")
    ctx = {"symbol": marche, "platform": PLATEFORME, "strategy": STRATEGIE, "side": "buy",
           "target": sig.target}
    prix = AdvisorContext(**ctx, entry=sig.entry, stop=sig.stop, now=float(signal_ts),
                          candles=fenetre)
    conseillers = [NewsWatch(s.analysts.news_watch, None, atr_n),
                   FinancialAnalyst(s.analysts.financial, atr_n)]
    bloques = [v.advisor for v in run_chain(conseillers, prix, live=True) if v.blocked]
    if bloques:
        return _refuser(etat, marche, signal_ts, f"conseiller {bloques[0]}")
    br = _disjoncteurs(etat, s, maintenant)
    ouvertes = [{"platform": PLATEFORME, "market": k, **p} for k, p in etat["positions"].items()]
    aujourd_hui = sum(1 for t in etat["ouvertes_le"].values() if t // JOUR == maintenant // JOUR)
    pourquoi = br.can_enter(PLATEFORME, ouvertes, aujourd_hui)
    if pourquoi:
        return _refuser(etat, marche, signal_ts, pourquoi)
    frais = couts.fee_pct / 100
    qty, raison = position_size(
        etat["solde"], entree, sig.stop, entree * couts.spread_pct / 100, 2 * frais * entree,
        s.risk.risk_per_trade_pct * br.size_multiplier(PLATEFORME), s.risk.max_position_pct, 0.0,
        s.risk.small_account_max_risk_pct, s.risk.max_spread_to_stop, 1.0)
    if qty <= 0:
        return _refuser(etat, marche, signal_ts, f"taille : {raison}")
    risque_pct = qty * (entree - sig.stop + 2 * frais * entree) / etat["solde"] * 100
    recents = [dict(t, ts=t["sortie_ts"], ts_close=t["sortie_ts"], market=t["marche"])
               for t in etat["fermees"][::-1][:50]]
    avis = RiskAnalyst(s.analysts.risk).review(AdvisorContext(
        **ctx, entry=entree, stop=sig.stop, now=maintenant, candles=None, equity=etat["solde"],
        equity_24h=[v for t, v in etat["historique"] if t >= maintenant - JOUR],
        open_rows=ouvertes, trades=recents, risk_pct=risque_pct))
    if avis.blocked:
        return _refuser(etat, marche, signal_ts, f"risques : {avis.reason}")
    etat["positions"][marche] = {"signal_ts": signal_ts, "entree_ts": float(signal_ts),
                                 "entree": float(entree), "stop": float(sig.stop),
                                 "stop_initial": float(sig.stop), "meilleur": float(entree),
                                 "objectif": float(sig.target), "qty": float(qty)}
    etat["ouvertes_le"][marche] = maintenant


def pas(etat: dict, s, marche: str, jours: pd.DataFrame, minutes: pd.DataFrame,
        maintenant: float) -> None:
    """Un passage pour un marché. `jours` : bougies d'1 jour, la dernière est celle EN COURS.
    `minutes` : bougies d'1 minute depuis la dernière vérification."""
    closes, en_cours = jours.iloc[:-1], jours.iloc[-1]
    dernier = int(closes["close_ts"].iloc[-1])
    vu = etat["vu"].get(marche)
    if vu is None:                                   # premier passage : rien d'antérieur à l'essai
        etat["vu"][marche] = dernier
        return
    params, atr_n = s.strategies.params(STRATEGIE), s.strategies.atr_period
    for i in range(len(closes)):
        cloture = int(closes["close_ts"].iloc[i])
        if cloture <= vu:
            continue
        surveiller(etat, s, marche, minutes[minutes["ts"] < cloture])
        pos = etat["positions"].get(marche)
        if pos and EXITS[STRATEGIE](closes.iloc[:i + 1].tail(CANDLES), {"side": "buy"}, params,
                                    atr_n):
            suivante = en_cours if i + 1 == len(closes) else closes.iloc[i + 1]
            _fermer(etat, s, marche, float(suivante["open"]), float(cloture),
                    "sortie de la stratégie")
        elif pos:
            _suivre(etat, s, marche, float(closes["close"].iloc[i]))
        # minutes déjà vues : ni pour un nouvel achat, ni contre un stop relevé après elles
        minutes = minutes[minutes["ts"] >= cloture]
        etat["vu"][marche] = cloture
        if cloture == dernier and marche not in etat["positions"]:
            _entrer(etat, s, marche, closes, float(en_cours["open"]), cloture, maintenant)
    surveiller(etat, s, marche, minutes)
    _lire_capital(etat, s, maintenant)
