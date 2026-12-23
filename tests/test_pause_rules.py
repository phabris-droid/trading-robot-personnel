"""Décision D2 (30 nov.) : règles automatiques de pause dans le moteur, données simulées.
Aucune règle ne ferme une position ni ne déclenche l'arrêt d'urgence."""
import numpy as np
import pandas as pd

from tradebot.engine import Engine
from tradebot.journal import Journal
from tradebot.risk import rules
from tradebot.settings import load_settings

S = load_settings("config/config.yaml")
H = 3600
NOW = 1_790_000_000 - 1_790_000_000 % 86_400 + 12 * H


def _df(closes, end=NOW):
    closes = np.asarray(closes, dtype=float)
    n = len(closes)
    ts = (end - end % H) - n * H + np.arange(n) * H
    return pd.DataFrame({"ts": ts, "close_ts": ts + H, "open": closes, "high": closes + 0.2,
                         "low": closes - 0.2, "close": closes, "volume": 1.0})


FALLING = np.linspace(100, 80, 80)
RECOVERED = list(np.linspace(100, 80, 40)) + [80] * 15 + list(np.linspace(80, 84, 25))


class Broker:
    """Plateforme simulée : bougies au choix, capital au choix, aucune position."""

    def __init__(self, closes):
        self.closes = closes
        self.value = 1000.0
        self.closed = []
        self.now = NOW                    # heure de la dernière bougie servie

    def candles(self, symbol, limit=300):
        return _df(self.closes, end=self.now).tail(limit).reset_index(drop=True)

    def equity(self):
        return self.value

    def positions(self):
        return []

    def close_position(self, pid):
        self.closed.append(pid)


def _engine(tmp_path, broker, clock=None, journal=None):
    journal = journal or Journal(tmp_path / "tradebot_demo.db", "demo")
    alerts = []
    eng = Engine(S, journal, connectors={}, alert=lambda lvl, msg: alerts.append((lvl, msg)),
                 clock=clock or (lambda: NOW))
    eng.brokers["binance"] = broker
    eng._legacy_checked = True
    return eng, journal, alerts


def test_rule_1_pauses_each_market_and_lifts_it_when_the_decline_stopped(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._breaker_events("binance", ["regle1"])
    assert {c["origin"] for c in eng.pause_causes()} == {rules.REGLE1}
    eng._lift_recovered(NOW)                               # baisse qui continue
    assert eng.auto_causes("BTCUSDT", "binance")
    broker.closes, broker.now = RECOVERED, NOW + H         # bougie suivante : baisse arrêtée
    eng._lift_recovered(NOW + H)
    assert eng.auto_causes("BTCUSDT", "binance") == []
    assert eng.status() == "actif" and broker.closed == []
    assert any("levée — baisse arrêtée" in m for _, m in alerts)


def test_a_manual_pause_is_never_lifted_by_rules_1_or_2(tmp_path):
    broker = Broker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.pause_entries("tableau de bord")
    eng._breaker_events("binance", ["regle1"])
    eng._rule2("binance", ["ETHUSDT"], "test", NOW - 1)
    eng._lift_recovered(NOW)
    assert eng.auto_causes("BTCUSDT", "binance") == []     # cause de la règle levée…
    assert eng.control["paused"] == "tableau de bord"       # …mais la pause manuelle reste
    assert eng.status() == "en pause"
    assert any("reste en pause" in m and "manuelle" in m for _, m in alerts)


def test_no_automatic_resume_after_an_emergency_stop(tmp_path):
    broker = Broker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.request_emergency_stop("test")
    eng._emergency_close()                                 # rien d'ouvert : terminé
    assert eng.control["emergency"] is False
    eng._breaker_events("binance", ["regle1"])
    eng._lift_recovered(NOW)
    assert eng.control["paused"] and eng.control["paused_origin"] == rules.URGENCE
    assert eng.status() == "en pause"


def test_no_rule_ever_triggers_the_emergency_stop(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    for ev in ("regle1", "plancher", "etat_corrompu", "pause_jour"):
        eng._breaker_events("binance", [ev])
    eng._rule2("binance", ["BTCUSDT"], "test", NOW + 86_400)
    eng._apply_rules(NOW)
    assert eng.control["emergency"] is False and broker.closed == []


def test_floor_is_never_lifted_automatically_and_recommends_the_emergency_stop(tmp_path):
    broker = Broker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._breaker_events("binance", ["plancher"])
    eng._lift_recovered(NOW)
    assert [c["origin"] for c in eng.pause_causes()] == [rules.PLANCHER]
    assert any(lvl == "critical" and "envisagez ■ ARRÊT D'URGENCE" in m for lvl, m in alerts)
    assert eng.control["emergency"] is False


def test_a_restart_never_lifts_a_pause(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.pause_entries("tableau de bord")
    eng._breaker_events("binance", ["regle1", "plancher"])
    eng._rule2("binance", ["ETHUSDT"], "test", NOW + 86_400)
    restarted, _, _ = _engine(tmp_path, broker, journal=journal)
    origins = {c["origin"] for c in restarted.pause_causes()}
    assert {rules.MANUELLE, rules.REGLE1, rules.REGLE2, rules.PLANCHER} <= origins
    assert restarted.status() == "en pause"


def test_rule_2_pauses_a_full_day_then_tests_the_decline_before_resuming(tmp_path):
    """3 jours de baisse -> pause « règle 2 » 24 h ; avant la fin, aucun test ; le lendemain,
    baisse qui continue -> reste en pause et prévient ; baisse arrêtée -> reprise."""
    t = {"now": NOW}
    day_closes = [100] * 24 + [99] * 24 + [98] * 24 + [97] * 24 + [97] * 12
    broker = Broker(day_closes)
    eng, journal, alerts = _engine(tmp_path, broker, clock=lambda: t["now"])
    eng.settings = S.model_copy(update={"risk": S.risk.model_copy(update={
        "rules": S.risk.rules.model_copy(update={"down_days_scope": "actif"})})})
    eng._check_rule2(int(t["now"]))
    causes = [c for c in eng.pause_causes() if c["origin"] == rules.REGLE2]
    assert causes and all(c["until"] == NOW + 24 * H for c in causes)
    eng._check_rule2(int(t["now"]))                       # une seule fois par jour
    assert len([c for c in eng.pause_causes() if c["origin"] == rules.REGLE2]) == len(causes)
    eng._lift_recovered(int(t["now"]) + H)                 # journée en cours : rien
    assert [c for c in eng.pause_causes() if c["origin"] == rules.REGLE2]
    broker.closes, broker.now = FALLING, NOW + 25 * H
    t["now"] = NOW + 25 * H
    eng._lift_recovered(int(t["now"]))                     # le lendemain : baisse continue
    assert [c for c in eng.pause_causes() if c["origin"] == rules.REGLE2]
    assert any("baisse continue" in m for _, m in alerts)
    broker.closes, broker.now = RECOVERED, NOW + 26 * H
    eng._lift_recovered(int(t["now"]) + H)                 # baisse arrêtée : reprise
    assert not [c for c in eng.pause_causes() if c["origin"] == rules.REGLE2]


def test_entry_is_refused_while_an_automatic_cause_is_active(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._breaker_events("binance", ["regle1"])
    assert eng.auto_causes("BTCUSDT", "binance")[0]["origin"] == rules.REGLE1


def test_resume_lifts_every_cause_and_rearms_the_floor(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.breakers.update_equity("binance", 1000.0)
    eng.breakers.update_equity("binance", 700.0)
    eng.breakers.update_equity("binance", 700.0)
    eng._breaker_events("binance", ["regle1", "plancher"])
    eng.pause_entries("tableau de bord")
    eng.resume_entries()
    # « perte du jour » (CDC §4) n'est pas levée par Reprendre : elle finit à minuit UTC
    assert [c["origin"] for c in eng.pause_causes()] == [rules.PERTE_JOUR]
    assert not eng.breakers.floor_reached("binance") and eng.control["auto"] == []
    assert any("causes levées" in m for _, m in alerts)


# --- étape 5 : alerte + analyse détaillée -------------------------------------------------------

class QuoteBroker(Broker):
    def quote(self, symbol):
        return 99.9, 100.1


def test_every_event_sends_a_detailed_analysis_with_the_commands(tmp_path):
    broker = QuoteBroker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.equity["binance"] = 900.0
    journal.save_equity("binance", 1000.0, ts=NOW - 86_400)
    eng._breaker_events("binance", ["regle1"])
    text = alerts[-1][1]
    for part in ("ÉVÉNEMENT", "Cause", "Capital binance : 900.00 (départ 1000.00, -100.00 $",
                 "Baisse depuis le plus haut", "RSI 14", "ATR 14", "volume",
                 "Positions ouvertes", "Pause : oui", "Suite", "/ouvrir", "ARRÊT"):
        assert part in text, part
    assert eng.analyses()[0]["type"] == "regle1"


def test_same_alert_is_not_repeated_within_the_anti_spam_period(tmp_path):
    broker = QuoteBroker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._breaker_events("binance", ["plancher"])
    eng._breaker_events("binance", ["plancher"])
    assert sum("PLANCHER" in m for _, m in alerts) == 1


def test_claude_writes_the_analysis_when_available_and_history_survives_restart(tmp_path):
    broker = QuoteBroker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    seen = []
    eng.writer = lambda facts: (seen.append(facts), "Analyse rédigée par l'IA.")[1]
    eng._breaker_events("binance", ["regle1"])
    assert "Analyse rédigée par l'IA." in alerts[-1][1] and "Cause" in seen[0]
    restarted, _, _ = _engine(tmp_path, broker, journal=journal)
    assert restarted.analyses()[0]["type"] == "regle1"


def test_analysis_falls_back_to_calculations_when_the_ai_fails(tmp_path):
    broker = QuoteBroker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)

    def broken(facts):
        raise RuntimeError("API en panne")
    eng.writer = broken
    eng._breaker_events("binance", ["regle1"])
    assert "Cause" in alerts[-1][1] and "RSI 14" in alerts[-1][1]


# --- relecture du 2 décembre --------------------------------------------------------------------

def test_one_unreadable_market_never_blocks_the_rules_of_the_others(tmp_path):
    broker = Broker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._breaker_events("binance", ["regle1"])
    real = broker.candles

    def flaky(symbol, limit=300):
        if symbol == "BTCUSDT":
            raise ConnectionError("panne")
        return real(symbol, limit)
    broker.candles = flaky
    eng._apply_rules(NOW)
    assert eng.auto_causes("BTCUSDT", "binance")            # illisible : reste en pause
    assert not [c for c in eng.auto_causes("ETHUSDT", "binance")
                if c["origin"] == rules.REGLE1]             # les autres sont bien évalués


def test_rule_2_is_retried_when_the_data_was_missing(tmp_path):
    broker = Broker(FALLING)
    eng, journal, alerts = _engine(tmp_path, broker)
    real = broker.candles

    def down(symbol, limit=300):
        raise ConnectionError("panne")
    broker.candles = down
    eng._check_rule2(NOW)
    assert "BTCUSDT" not in eng.control["rule2_day"]
    broker.candles = real
    eng._check_rule2(NOW)
    assert "BTCUSDT" in eng.control["rule2_day"]


def test_forced_open_never_overrides_a_system_pause(tmp_path):
    broker = QuoteBroker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._pause("BTCUSDT", "position X à vérifier")
    eng.request_forced_open("BTCUSDT", "buy")
    eng._process_requests()
    assert journal.open_positions() == []
    assert any("ouverture forcée refusée" in m and "à vérifier" in m for _, m in alerts)


def test_suggestions_of_a_closed_position_disappear(tmp_path):
    broker = QuoteBroker(RECOVERED)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._new_suggestion({"id": "ferme", "platform": "binance", "market": "BTCUSDT"},
                        "conserver", "x")
    eng.control["gain_done"].append("ferme")
    eng._check_gains()
    assert eng.suggestions() == [] and eng.control["gain_done"] == []
