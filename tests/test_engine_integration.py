"""Moteur (CDC §3, §6, §9) : intégration avec un broker simulé sur 500 bougies et des pannes
injectées partout (plateforme et journal). Le moteur doit survivre, ne jamais laisser une
position sans protection plus d'un cycle, et ne prendre qu'une décision par bougie."""
import random
import sqlite3

import numpy as np
import pandas as pd
import pytest
from socle_helpers import en_reel

from tradebot.brokers.base import (
    BrokerUnavailable,
    OrderUncertain,
    PositionInconsistent,
    StopNotPlaced,
)
from tradebot.engine import Engine
from tradebot.journal import Journal
from tradebot.settings import load_settings

CONFIG = load_settings("config/config.yaml")


def _with_validation(on: bool):
    return CONFIG.model_copy(update={"engine": CONFIG.engine.model_copy(
        update={"owner_validation": on, "require_admissible": False})})


SETTINGS = _with_validation(False)      # ces tests exercent les entrées automatiques
H = 3600


def _market_data(seed: int, n: int = 900) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, 1.2, n))
    close = np.maximum(close, 5)
    return pd.DataFrame({
        "ts": np.arange(n) * H, "close_ts": (np.arange(n) + 1) * H,
        "open": close, "high": close + rng.uniform(0.1, 2, n),
        "low": close - rng.uniform(0.1, 2, n), "close": close,
        "volume": rng.uniform(1, 10, n)})


class FakeBroker:
    """Plateforme simulée : stops qui disparaissent, pannes aléatoires, ordres incertains."""

    def __init__(self, data: dict, fault_rate: float = 0.0, seed: int = 0):
        self.data, self.fault_rate = data, fault_rate
        self.rng = random.Random(seed)
        self.i = 300                       # nombre de bougies clôturées visibles
        self.pos: dict[str, dict] = {}
        self.pending: dict[str, tuple] = {}
        self.open_calls: list[str] = []
        self.ensure_failed: set[str] = set()
        self.broken_symbols: set[str] = set()

    def _fault(self, what: str) -> None:
        if self.rng.random() < self.fault_rate:
            raise BrokerUnavailable(f"panne simulée ({what})")

    def candles(self, symbol, limit=300):
        if symbol in self.broken_symbols:
            raise RuntimeError(f"réponse corrompue pour {symbol}")
        self._fault("candles")
        return self.data[symbol].iloc[max(0, self.i - limit):self.i].reset_index(drop=True)

    def quote(self, symbol):
        self._fault("quote")
        c = float(self.data[symbol]["close"].iloc[self.i - 1])
        return c * 0.9999, c * 1.0001

    def equity(self):
        self._fault("equity")
        return 10_000.0

    def min_qty(self, symbol):
        return 0.0

    def _create(self, cid, symbol, side, qty, stop, target):
        entry = float(self.data[symbol]["close"].iloc[self.i - 1])
        self.pos[cid] = {"id": cid, "symbol": symbol, "side": side, "qty": qty, "entry": entry,
                         "stop": stop, "target": target, "client_id": cid, "oco_id": "",
                         "protected": True, "closed": False}

    def open_position(self, symbol, side, qty, stop, target, client_id):
        self.open_calls.append(client_id)
        r = self.rng.random()
        if r < self.fault_rate / 2:                 # exécuté mais réponse perdue
            self.pending[client_id] = (symbol, side, qty, stop, target)
            raise OrderUncertain(client_id, "timeout simulé")
        if r < self.fault_rate:                     # stop refusé -> fermé aussitôt
            raise StopNotPlaced(client_id, closed=True, cause="stop refusé (simulé)")
        self._create(client_id, symbol, side, qty, stop, target)
        return client_id

    def recover_order(self, client_id, symbol, stop, target, **_context):
        self._fault("recover_order")
        if client_id in self.pos:
            return client_id
        if client_id in self.pending:
            sym, side, qty, _s, _t = self.pending.pop(client_id)
            self._create(client_id, sym, side, qty, stop, target)
            return client_id
        return None

    def ensure_stop(self, position_id):
        # jamais deux pannes de suite sur la même position
        if position_id not in self.ensure_failed and self.rng.random() < self.fault_rate:
            self.ensure_failed.add(position_id)
            raise BrokerUnavailable("panne simulée (ensure_stop)")
        self.ensure_failed.discard(position_id)
        p = self.pos[position_id]
        if p["closed"]:
            return "closed_by_platform"
        if not p["protected"]:
            p["protected"] = True
            return "replaced"
        return "ok"

    def close_position(self, position_id):
        self._fault("close_position")
        self.pos[position_id]["closed"] = True

    def position(self, position_id):
        p = self.pos.get(position_id)
        return dict(p) if p else None

    def positions(self):
        return [dict(p) for p in self.pos.values() if not p["closed"]]

    def adopt_journal_row(self, row):
        self.pos.setdefault(row["id"], {
            "id": row["id"], "symbol": row["market"], "side": row["side"], "qty": row["qty"],
            "entry": row["entry"], "stop": row["stop"], "target": row["target"],
            "client_id": row["client_id"], "oco_id": "", "protected": False, "closed": False})

    def lose_stops(self, rate: float) -> None:
        """La plateforme « perd » des stops entre deux cycles."""
        for p in self.pos.values():
            if not p["closed"] and self.rng.random() < rate:
                p["protected"] = False


class FlakyJournal(Journal):
    rate = 0.0
    rng = random.Random(1)

    def _apply(self, conn, ops):
        if self.rng.random() < self.rate:
            raise sqlite3.OperationalError("database or disk is full")
        return super()._apply(conn, ops)


def _engine(tmp_path, broker, journal=None, clock=None):
    journal = journal or Journal(tmp_path / "tradebot_demo.db", "demo")
    alerts = []
    clock = clock or (lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    eng = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                 alert=lambda lvl, msg: alerts.append((lvl, msg)), clock=clock)
    return eng, journal, alerts


DATA = {"BTCUSDT": _market_data(1), "ETHUSDT": _market_data(2), "SOLUSDT": _market_data(3)}


def test_500_candles_with_injected_failures(tmp_path):
    broker = FakeBroker(DATA, fault_rate=0.1, seed=42)
    journal = FlakyJournal(tmp_path / "tradebot_demo.db", "demo")
    journal.rate = 0.1
    eng, _, _ = _engine(tmp_path, broker, journal)
    unprotected_streak: dict[str, int] = {}

    for _ in range(500):
        broker.lose_stops(0.2)
        eng.cycle()                                 # ne doit jamais lever d'exception
        for p in broker.positions():
            if p["protected"]:
                unprotected_streak[p["id"]] = 0
            else:
                unprotected_streak[p["id"]] = unprotected_streak.get(p["id"], 0) + 1
                assert unprotected_streak[p["id"]] <= 1, f"{p['id']} sans stop > 1 cycle"
        broker.i += 1

    assert broker.open_calls, "le scénario doit produire des entrées"
    assert len(broker.open_calls) == len(set(broker.open_calls)), "deux ordres pour une bougie"
    assert eng.cycles == 500 and eng.last_cycle_ts is not None
    journal.rate = 0.0
    assert journal.flush()                          # tout est rattrapé après la panne
    opened_in_journal = {p["id"] for p in journal.open_positions()}
    assert opened_in_journal <= set(broker.pos)     # aucune position fantôme


def test_restart_never_trades_last_seen_candle(tmp_path):
    broker = FakeBroker(DATA)
    eng, journal, _ = _engine(tmp_path, broker)
    eng.cycle()                                     # premier démarrage : bougie mémorisée
    assert broker.open_calls == []
    for sym in DATA:
        assert journal.last_candle_seen(sym) == DATA[sym]["close_ts"].iloc[broker.i - 1]
    # redémarrage sur la même bougie : nouvelle instance, même journal
    calls = list(broker.open_calls)
    eng2, _, _ = _engine(tmp_path, broker, journal)
    eng2.cycle()
    assert broker.open_calls == calls


def test_error_on_one_market_does_not_blind_the_others(tmp_path):
    broker = FakeBroker(DATA)
    broker.broken_symbols = {"BTCUSDT"}
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    assert journal.last_candle_seen("ETHUSDT") is not None
    assert journal.last_candle_seen("SOLUSDT") is not None
    assert journal.last_candle_seen("BTCUSDT") is None
    assert any("BTCUSDT" in msg for _lvl, msg in alerts)


def test_platform_down_at_start_is_retried_every_5_minutes(tmp_path):
    broker = FakeBroker(DATA)
    t = {"now": 1_000_000}
    attempts = []

    def connect():
        attempts.append(t["now"])
        if len(attempts) == 1:
            raise BrokerUnavailable("Binance injoignable")
        return broker

    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    eng = Engine(SETTINGS, journal, connectors={"binance": connect},
                 alert=lambda *_: None, clock=lambda: t["now"])
    eng.cycle()
    assert "binance" not in eng.brokers
    t["now"] += 60
    eng.cycle()
    assert len(attempts) == 1                       # pas de nouvel essai avant 5 min
    t["now"] += 300
    eng.cycle()
    assert eng.brokers["binance"] is broker


def test_lost_stop_is_replaced_and_inconsistent_position_pauses_market(tmp_path):
    from tradebot.brokers.base import PositionInconsistent

    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    broker._create("x1", "ETHUSDT", "buy", 1.0, 1.0, 1e6)
    journal.open_position("x1", "binance", "ETHUSDT", "buy", 1.0, broker.pos["x1"]["entry"],
                          1.0, 1e6, client_id="x1")
    broker.pos["x1"]["protected"] = False
    eng.cycle()
    assert broker.pos["x1"]["protected"] is True

    def inconsistent(_pid):
        raise PositionInconsistent("x1", "solde introuvable")
    broker.ensure_stop = inconsistent
    eng.cycle()
    assert "ETHUSDT" in eng.paused
    assert any(lvl == "critical" for lvl, _ in alerts)


@pytest.mark.parametrize("side,quote_hits_stop", [("buy", True), ("buy", False)])
def test_software_stop_closes_position(tmp_path, side, quote_hits_stop):
    broker = FakeBroker(DATA)
    eng, journal, _ = _engine(tmp_path, broker)
    eng.cycle()
    price = float(DATA["SOLUSDT"]["close"].iloc[broker.i - 1])
    stop = price * (1.5 if quote_hits_stop else 0.5)
    entry = stop * 1.1 if quote_hits_stop else price
    broker._create("s1", "SOLUSDT", side, 1.0, stop, entry * 10)
    journal.open_position("s1", "binance", "SOLUSDT", side, 1.0, entry, stop, entry * 10,
                          client_id="s1")
    eng.cycle()
    assert broker.pos["s1"]["closed"] is quote_hits_stop


def test_ip_ban_blocks_new_entries_and_alerts(tmp_path):
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    broker.i += 50                                  # nouvelles bougies pendant le bannissement
    broker.banned_until = float(eng._clock()) + 3600
    calls = list(broker.open_calls)
    eng.cycle()
    assert broker.open_calls == calls
    assert any(lvl == "critical" and "418" in msg for lvl, msg in alerts)


def test_d2_drawdown_pauses_entries_and_never_closes_anything(tmp_path):
    """Décision D2 : baisse confirmée de 20 % -> règle 1 ET plancher : entrées en pause avec
    leur origine, AUCUNE position fermée, AUCUN arrêt d'urgence ; alerte qui peut recommander
    l'arrêt d'urgence. Seul ▶ Reprendre lève le plancher."""
    broker = FakeBroker(DATA)
    equity = {"value": 10_000.0}
    broker.equity = lambda: equity["value"]
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    broker._create("x1", "ETHUSDT", "buy", 1.0, 1.0, 1e6)
    journal.open_position("x1", "binance", "ETHUSDT", "buy", 1.0, broker.pos["x1"]["entry"],
                          1.0, 1e6, client_id="x1")
    equity["value"] = 8_000.0
    eng.cycle()                                     # chute de 20 % : à confirmer
    eng.cycle()                                     # confirmée : règle 1 + plancher
    assert broker.pos["x1"]["closed"] is False      # JAMAIS de fermeture par une règle
    assert len(journal.open_positions()) == 1
    assert eng.control["emergency"] is False        # jamais d'arrêt d'urgence automatique
    origins = {c["origin"] for c in eng.pause_causes()}
    assert {"règle 1", "plancher"} <= origins
    assert eng.status() == "en pause"
    assert any("PLANCHER" in msg and "ARRÊT D'URGENCE" in msg for _, msg in alerts)
    calls = list(broker.open_calls)
    broker.i += 50
    eng.cycle()
    assert broker.open_calls == calls               # aucune nouvelle entrée
    eng.resume_entries()                            # ▶ Reprendre du propriétaire
    assert eng.pause_causes() == [] and not eng.breakers.floor_reached("binance")


# --- étape 5 : arrêt d'urgence, pause, réconciliation ----------------------------------------

def _with_positions(tmp_path, n=2, journal=None):
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker, journal)
    eng.cycle()
    for i, sym in enumerate(["ETHUSDT", "SOLUSDT"][:n]):
        pid = f"u{i}"
        broker._create(pid, sym, "buy", 1.0, 1.0, 1e6)
        journal.open_position(pid, "binance", sym, "buy", 1.0, broker.pos[pid]["entry"], 1.0,
                              1e6, client_id=pid)
    return broker, eng, journal, alerts


def test_emergency_stop_retries_every_cycle_and_alerts_every_5_attempts(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path)
    real_close = broker.close_position
    failures = {"left": 10}                       # 2 positions × 5 tentatives échouées

    def flaky_close(pid):
        if failures["left"] > 0:
            failures["left"] -= 1
            raise BrokerUnavailable("plateforme saturée")
        real_close(pid)
    broker.close_position = flaky_close
    eng.request_emergency_stop("test")
    for _ in range(4):
        eng.cycle()
    assert journal.open_positions() != []
    criticals = [m for lvl, m in alerts if lvl == "critical" and "encore ouverte" in m]
    assert criticals == []
    eng.cycle()                                    # 5e tentative : alerte groupée
    assert any("après 5 tentatives" in m for lvl, m in alerts if lvl == "critical")
    for _ in range(3):
        eng.cycle()
    assert journal.open_positions() == []
    assert all(p["closed"] for p in broker.pos.values())
    assert eng.control["emergency"] is False and "terminé" in eng.control["paused"]


def test_emergency_blocks_entries_and_resume_until_everything_is_closed(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path)
    broker.close_position = lambda pid: (_ for _ in ()).throw(BrokerUnavailable("coupure"))
    eng.request_emergency_stop()
    eng.resume_entries()
    assert eng.control["emergency"] is True                 # reprise refusée
    calls = list(broker.open_calls)
    broker.i += 50
    eng.cycle()
    assert broker.open_calls == calls                       # aucune entrée


def test_emergency_state_survives_a_restart(tmp_path):
    broker, eng, journal, _ = _with_positions(tmp_path)
    broker.close_position = lambda pid: (_ for _ in ()).throw(BrokerUnavailable("coupure"))
    eng.request_emergency_stop()
    eng.cycle()
    restarted, _, _ = _engine(tmp_path, broker, journal)
    assert restarted.control["emergency"] is True


def test_pause_and_resume_entries(tmp_path):
    broker = FakeBroker(DATA)
    eng, _, _ = _engine(tmp_path, broker)
    eng.cycle()
    eng.pause_entries("vacances")
    calls = list(broker.open_calls)
    broker.i += 100
    eng.cycle()
    assert broker.open_calls == calls
    eng.resume_entries()
    assert eng.control["paused"] == ""


def test_emergency_closes_everything_despite_random_failures(tmp_path):
    """Simulation de pannes (étape 5) : pannes aléatoires sur le broker ET le journal ;
    l'arrêt d'urgence finit toujours par tout fermer."""
    broker = FakeBroker(DATA, fault_rate=0.3, seed=7)
    journal = FlakyJournal(tmp_path / "tradebot_demo.db", "demo")
    eng, _, _ = _engine(tmp_path, broker, journal)
    eng.cycle()
    for i, sym in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT"]):
        broker._create(f"r{i}", sym, "buy", 1.0, 1.0, 1e6)
        journal.open_position(f"r{i}", "binance", sym, "buy", 1.0, broker.pos[f"r{i}"]["entry"],
                              1.0, 1e6, client_id=f"r{i}")
    journal.rate = 0.2
    eng.request_emergency_stop("simulation de pannes")
    for _ in range(60):
        eng.cycle()
        if not eng.control["emergency"]:
            break
    assert eng.control["emergency"] is False
    assert all(p["closed"] for p in broker.pos.values())


def test_reconciliation_records_a_position_lost_by_the_journal(tmp_path):
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    broker._create("perdu", "SOLUSDT", "buy", 1.0, 1.0, 1e6)   # écriture journal perdue
    eng._reconcile()
    assert [p["id"] for p in journal.open_positions()] == ["perdu"]
    assert any("rattrapée" in m for _, m in alerts)


# --- étape 6 : deux plateformes simulées, 500 bougies, pannes injectées ------------------------

DATA_CFD = {"EURUSD": _market_data(4), "GBPUSD": _market_data(5), "GOLD": _market_data(6)}


def test_two_platforms_500_candles_with_failures_and_one_down_at_start(tmp_path):
    """Binance et Capital.com simulés, pannes aléatoires sur les deux et sur le journal ;
    Capital.com est en panne au démarrage : Binance continue, Capital.com est reconnecté
    plus tard ; aucune position sans stop plus d'un cycle, une décision par bougie."""
    bn = FakeBroker(DATA, fault_rate=0.1, seed=11)
    cfd = FakeBroker(DATA_CFD, fault_rate=0.1, seed=12)
    journal = FlakyJournal(tmp_path / "tradebot_demo.db", "demo")
    journal.rate = 0.05
    attempts = []

    def connect_cfd():
        attempts.append(bn.i)
        if len(attempts) <= 3:                       # en panne pendant les premiers essais
            raise BrokerUnavailable("Capital.com injoignable")
        return cfd

    eng = Engine(SETTINGS, journal, connectors={"binance": lambda: bn, "capital": connect_cfd},
                 alert=lambda *_: None,
                 clock=lambda: bn.data["BTCUSDT"]["close_ts"].iloc[bn.i - 1])
    streak: dict[str, int] = {}
    binance_before_capital = None
    for _ in range(500):
        bn.lose_stops(0.2)
        cfd.lose_stops(0.2)
        eng.cycle()
        if "capital" in eng.brokers and binance_before_capital is None:
            binance_before_capital = len(bn.open_calls)
        for p in bn.positions() + cfd.positions():
            streak[p["id"]] = 0 if p["protected"] else streak.get(p["id"], 0) + 1
            assert streak[p["id"]] <= 1, f"{p['id']} sans stop > 1 cycle"
        bn.i += 1
        cfd.i += 1

    assert len(attempts) >= 4 and "capital" in eng.brokers   # reconnecté après la panne
    assert binance_before_capital is not None
    assert bn.open_calls and cfd.open_calls                   # les deux plateformes tradent
    for calls in (bn.open_calls, cfd.open_calls):
        assert len(calls) == len(set(calls)), "deux ordres pour une même bougie"
    journal.rate = 0.0
    assert journal.flush()
    opened = {p["id"] for p in journal.open_positions()}
    assert opened <= set(bn.pos) | set(cfd.pos)               # aucune position fantôme
    forex_open = [p for p in journal.open_positions() if p["platform"] == "capital"]
    assert len(forex_open) <= SETTINGS.risk.max_forex_positions
    assert len(journal.open_positions()) <= SETTINGS.risk.max_open_positions


# --- étape 7 : l'équipe d'analyse peut bloquer une entrée ---------------------------------------

def test_blocking_advisor_prevents_entries_and_decision_is_journaled(tmp_path):
    from tradebot.analysts.base import Advisor, Verdict

    class AlwaysBlock(Advisor):
        name = "veille"

        def review(self, ctx):
            return Verdict(self.name, True, "annonce majeure simulée")

    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    alerts = []
    eng = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                 alert=lambda lvl, msg: alerts.append(msg),
                 clock=lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1],
                 analysts=[AlwaysBlock()])
    for _ in range(300):
        eng.cycle()
        broker.i += 1
    assert broker.open_calls == []
    blocked = journal._read("SELECT * FROM decisions WHERE advisor='veille'")
    assert blocked and all(d["blocked"] == 1 for d in blocked)
    assert any("bloquée par veille" in m for m in alerts)


# --- K1 : une lecture de capital aberrante n'est jamais enregistrée ----------------------------

def test_aberrant_equity_read_is_not_journaled_nor_used(tmp_path):
    broker = FakeBroker(DATA)
    equity = {"value": 10_000.0}
    broker.equity = lambda: equity["value"]
    eng, journal, _ = _engine(tmp_path, broker)
    eng.cycle()
    equity["value"] = 30_000.0                     # lecture aberrante isolée (x3)
    eng.cycle()
    assert eng.equity["binance"] == 10_000.0
    equity["value"] = 10_000.0
    eng.cycle()
    values = [p["value"] for p in journal.equity_history("binance")]
    assert 30_000.0 not in values and values               # jamais vue par l'analyste


# --- K5 : les conseillers voient le risque réel du trade -----------------------------------------

def test_advisors_receive_the_real_risk_of_the_sized_trade(tmp_path):
    from tradebot.analysts.base import Advisor, Verdict

    seen = []

    class Spy(Advisor):
        name = "espion"

        def review(self, ctx):
            seen.append(ctx)
            return Verdict(self.name, False)

    broker = FakeBroker(DATA)
    sizes = {}
    real_open = broker.open_position

    def open_position(symbol, side, qty, stop, target, client_id):
        sizes[symbol] = qty
        return real_open(symbol, side, qty, stop, target, client_id)
    broker.open_position = open_position
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    eng = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                 alert=lambda *_: None,
                 clock=lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1],
                 analysts=[Spy()])
    for _ in range(200):
        eng.cycle()
        broker.i += 1
        if sizes:
            break
    assert seen and sizes
    ctx = next(c for c in seen if c.symbol in sizes)
    fee = SETTINGS.costs.binance.fee_pct / 100
    expected = sizes[ctx.symbol] * (abs(ctx.entry - ctx.stop) + 2 * fee * ctx.entry) \
        / ctx.equity * 100
    assert ctx.risk_pct == pytest.approx(expected)
    assert 0 < ctx.risk_pct <= SETTINGS.risk.small_account_max_risk_pct


def test_market_pause_survives_restart_and_is_lifted_by_resume(tmp_path):
    """K8 : une pause par marché (ordre incertain, position incohérente…) n'est pas oubliée
    au redémarrage ; /reprendre la lève et l'efface du journal."""
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng._pause("ETHUSDT", "position incohérente")
    restarted, _, _ = _engine(tmp_path, broker, journal)
    assert restarted.paused == {"ETHUSDT": "position incohérente"}
    assert restarted.status() != "actif"
    restarted.resume_entries()
    assert restarted.paused == {}
    again, _, _ = _engine(tmp_path, broker, journal)
    assert again.paused == {} and again.status() == "actif"


def test_control_state_is_safe_across_threads():
    """A4 : Telegram et le tableau de bord modifient l'état de contrôle pendant que le moteur
    met des marchés en pause : jamais d'erreur « dictionary changed size during iteration »."""
    import threading

    eng = Engine(SETTINGS, None, connectors={}, alert=lambda *_: None)
    errors: list[BaseException] = []

    def worker(k):
        try:
            for i in range(300):
                if k == 0:
                    eng._pause(f"M{i}", "test")
                elif k == 1:
                    eng.resume_entries()
                elif k == 2:
                    eng._save_control()
                    eng.paused_markets()
                else:
                    eng.pause_entries("test")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert eng.paused is eng.control["markets"]


def test_closed_trade_uses_the_real_exit_price_when_known(tmp_path):
    """A6 : le prix exécuté donné par la plateforme fait foi pour le P&L."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]
    broker.exit_price = lambda pid: row["entry"] + 3.0
    eng._record_close(row, broker, "test")
    [trade] = journal.recent_trades(1)
    assert trade["exit"] == pytest.approx(row["entry"] + 3.0)
    fees = (2 * row["entry"] + 3.0) * row["qty"] * SETTINGS.costs.binance.fee_pct / 100
    assert trade["pnl"] == pytest.approx(3.0 * row["qty"] - fees)


def test_estimated_exit_price_is_flagged_by_an_alert(tmp_path):
    """Démo du 5 déc. : sortie inconnue et marché fermé -> P&L calculé au prix d'entrée ;
    une alerte dit désormais que ce résultat est estimé."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=1)
    alerts = []
    eng.alert = lambda level, msg: alerts.append((level, msg))
    row = journal.open_positions()[0]
    broker.exit_price = lambda pid: None

    def closed(symbol):
        raise RuntimeError("marché fermé")
    broker.quote = closed
    eng._record_close(row, broker, "stop/objectif plateforme")
    assert any(lv == "warning" and "ESTIMÉ" in m for lv, m in alerts)


def test_equity_is_journaled_at_most_every_n_minutes(tmp_path):
    """A7 : un point de capital toutes les equity_save_minutes, pas à chaque cycle."""
    now = {"t": T_EQ}
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    eng = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None, clock=lambda: now["t"])
    step = SETTINGS.engine.equity_save_minutes * 60
    for dt in (0, 30, 60, step - 1, step, step + 30):
        now["t"] = T_EQ + dt
        eng._save_equity("binance", 100.0 + dt)
    points = journal.equity_points(T_EQ - 1)
    assert [p["value"] for p in points] == [100.0, 100.0 + step]


T_EQ = 1_790_000_000.0


def test_candles_are_not_refetched_before_the_next_candle_closes(tmp_path):
    """A8 : une seule lecture des bougies par marché et par heure, pas une par cycle."""
    broker = FakeBroker(DATA)
    now = {"t": float(DATA["BTCUSDT"]["close_ts"].iloc[broker.i - 1]) + 60}
    eng, _, _ = _engine(tmp_path, broker, clock=lambda: now["t"])
    calls = []
    real = broker.candles
    broker.candles = lambda symbol, limit=300: calls.append(symbol) or real(symbol, limit)
    eng.cycle()
    first = len(calls)
    assert first >= 1
    for _ in range(5):                               # cycles dans la même heure
        now["t"] += 60
        eng.cycle()
    assert len(calls) == first
    broker.i += 1                                    # nouvelle bougie close
    now["t"] = float(DATA["BTCUSDT"]["close_ts"].iloc[broker.i - 1]) + 60
    eng.cycle()
    assert len(calls) > first


@pytest.mark.parametrize("mode", ["demo", "live"])
def test_capital_account_not_in_usd_alerts_and_pauses_in_live(mode):
    """A10 : compte Capital.com hors USD -> alerte critique ; en réel, marchés en pause."""
    class EurBroker:
        account_currency = "EUR"

    alerts = []
    settings = SETTINGS.model_copy(update={"mode": mode})
    eng = Engine(settings, None, connectors={"capital": EurBroker},
                 alert=lambda lvl, msg: alerts.append((lvl, msg)), clock=lambda: 1e9)
    eng._connect(int(1e9))
    assert any(lvl == "critical" and "EUR" in msg for lvl, msg in alerts)
    capital = {m.symbol for m in SETTINGS.markets if m.platform == "capital"}
    assert set(eng.paused) == (capital if mode == "live" else set())


def test_adv14_unreadable_journal_at_restart_never_forgets_emergency_stop(tmp_path):
    """M3 / ADV14 : contrôle illisible au démarrage -> entrées refusées, relu au retour."""
    from test_breakers import BrokenJournal

    j = BrokenJournal(tmp_path / "data" / "tradebot_demo.db", "demo")
    Engine(SETTINGS, j, connectors={}, alert=lambda *_: None,
           clock=lambda: 1e9).request_emergency_stop("test")
    j.broken = True                              # redémarrage pendant la panne
    engine = Engine(SETTINGS, j, connectors={}, alert=lambda *_: None, clock=lambda: 1e9 + 60)
    assert engine.status() == "en pause"         # état inconnu : prudence
    j.broken = False
    engine.cycle()
    # relu au retour du journal puis exécuté : aucune position, donc terminé aussitôt, et les
    # entrées restent en pause jusqu'à /reprendre (jamais « actif » par oubli)
    assert "arrêt d'urgence" in engine.control["paused"]
    assert engine.status() == "en pause"


def test_adv15_a_failing_step_never_blocks_emergency_close_nor_heartbeat(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    eng._read_equity = lambda: (_ for _ in ()).throw(ValueError("état illisible"))
    eng.request_emergency_stop("test")
    eng.cycle()
    assert journal.open_positions() == []
    assert eng.last_cycle_ts is not None
    assert any("étape capital" in m for _, m in alerts)


def test_uncertain_orders_count_in_position_limits(tmp_path):
    """M9 : 3 positions ouvertes + 1 ordre incertain = plafond de 4 atteint."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=2)
    journal.open_position("u9", "binance", "BTCUSDT", "buy", 1.0, 100.0, 90.0, 120.0,
                          client_id="u9")
    journal.save_order(client_id="c-unc", platform="capital", market="EURUSD", side="buy",
                       qty=500, status="uncertain", stop=1.07, target=1.10, strategy="x")
    eng._equity_ts["capital"] = eng.now()          # capital confirmé (T8)
    assert eng._engine_checks("GBPUSD", "capital") is not None
    assert "incertain" in eng._engine_checks("EURUSD", "capital")


def test_emergency_is_not_finished_while_an_order_is_uncertain(tmp_path):
    """m1 : ordre incertain = position peut-être ouverte : l'arrêt d'urgence continue."""
    broker, eng, journal, alerts = _with_positions(tmp_path, n=0)
    journal.save_order(client_id="c-unc", platform="binance", market="BTCUSDT", side="buy",
                       qty=0.001, status="uncertain", stop=90.0, target=120.0, strategy="x")
    eng.request_emergency_stop("test")
    eng._emergency_close()
    assert eng.control["emergency"] is True
    journal.save_order(client_id="c-unc", platform="binance", market="BTCUSDT", side="buy",
                       qty=0.001, status="rejected")
    eng._emergency_close()
    assert eng.control["emergency"] is False


def test_replaced_oco_reference_is_journaled(tmp_path):
    """M2 : l'identifiant de l'OCO reposé est enregistré (repris au redémarrage)."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=1)
    real = broker.position
    broker.ensure_stop = lambda pid: "replaced"
    broker.position = lambda pid: {**(real(pid) or {}), "oco_id": f"{pid}-o2"}
    eng._manage_positions()
    assert journal.position("u0")["protection_ref"] == "u0-o2"


def test_size_uses_current_price_and_refuses_price_beyond_stop():
    """M6 : taille sur le prix actuel ; prix déjà sous le stop -> aucune entrée."""
    from types import SimpleNamespace

    eng = Engine(SETTINGS, None, connectors={}, alert=lambda *_: None)
    eng.equity["binance"] = 1000.0
    market = next(m for m in SETTINGS.markets if m.symbol == "BTCUSDT")
    sig = SimpleNamespace(side="buy", entry=100.0, stop=95.0, target=120.0)
    quote = {"q": (89.9, 90.0)}
    broker = SimpleNamespace(quote=lambda s: quote["q"], min_qty=lambda s: 0.0)
    qty, why = eng._size(market, broker, sig)
    assert qty == 0 and "hors" in why
    quote["q"] = (99.0, 99.1)
    near, _ = eng._size(market, broker, sig)
    quote["q"] = (97.0, 97.1)
    closer, _ = eng._size(market, broker, sig)
    assert closer > near > 0                  # plus près du stop -> plus grande taille


def test_stale_signal_is_not_traded(tmp_path):
    """M6 : bougie clôturée depuis plus de signal_max_age_minutes -> aucune entrée."""
    broker = FakeBroker(DATA)
    late = {"t": 0.0}
    eng, journal, _ = _engine(tmp_path, broker, clock=lambda: late["t"])
    late["t"] = float(DATA["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    eng.cycle()                                     # 1re bougie mémorisée
    broker.i += 1
    late["t"] = float(DATA["BTCUSDT"]["close_ts"].iloc[broker.i - 1]) + 3 * 3600 - 60
    eng._decide(next(m for m in SETTINGS.markets if m.symbol == "BTCUSDT"))
    assert broker.open_calls == []


def test_audit2_state_saved_during_outage_never_overwrites_the_emergency_stop(tmp_path):
    """Audit trading n° 2 : pendant la panne du journal au démarrage, une pause par marché ou
    un /reprendre ne doivent jamais écraser l'arrêt d'urgence enregistré."""
    from test_breakers import BrokenJournal

    j = BrokenJournal(tmp_path / "data" / "tradebot_demo.db", "demo")
    Engine(SETTINGS, j, connectors={}, alert=lambda *_: None,
           clock=lambda: 1e9).request_emergency_stop("test")
    j.broken = True
    eng = Engine(SETTINGS, j, connectors={}, alert=lambda *_: None, clock=lambda: 1e9 + 60)
    eng._pause("BTCUSDT", "avoir inexpliqué")
    eng.resume_entries()                         # refusé : état non relu
    j.broken = False
    j.flush()                                    # rejeu des écritures en attente
    eng._reload_control()
    assert eng.control["emergency"] is True
    assert eng.paused == {"BTCUSDT": "avoir inexpliqué"}


def test_audit12_unreadable_engine_state_pauses_entries(tmp_path):
    j = Journal(tmp_path / "tradebot_demo.db", "demo")
    j.set_state("engine", "[1, 2]")              # JSON valide mais pas un objet
    eng = Engine(SETTINGS, j, connectors={}, alert=lambda *_: None)
    assert eng.status() == "en pause" and "illisible" in eng.control["paused"]


def test_audit3_order_left_pending_by_a_crash_is_searched_as_uncertain(tmp_path):
    """Audit trading n° 3 : achat envoyé puis robot tué avant la fin : au redémarrage,
    l'ordre est recherché (jamais oublié, jamais renvoyé)."""
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    journal.save_order(client_id="BTCUSDT-crash", platform="binance", market="BTCUSDT",
                       side="buy", qty=0.001, status="pending", stop=90.0, target=120.0,
                       strategy="breakout")
    eng, _, alerts = _engine(tmp_path, broker, journal)
    eng.cycle()
    assert journal.orders("pending") == []
    assert [o["client_id"] for o in journal.orders()
            if o["status"] in ("uncertain", "filled", "rejected")] == ["BTCUSDT-crash"]
    assert any("interrompu" in m for _, m in alerts)


def test_audit6_inconsistent_position_keeps_its_software_stop(tmp_path):
    """Audit trading n° 6 : ensure_stop en erreur, prix sous le stop : la position est fermée
    par le stop logiciel."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]

    def broken(pid):
        raise PositionInconsistent(pid, "sortie partielle")
    broker.ensure_stop = broken
    broker.quote = lambda symbol: (row["stop"] * 0.99, row["stop"] * 0.995)
    eng._manage_positions()
    assert journal.open_positions() == []


def test_software_stop_without_price_is_not_reported_as_a_failed_close(tmp_path):
    """Audit du 18 nov. : prix indisponible = stop logiciel non vérifié (erreur), jamais
    l'alerte critique « fermeture impossible » ; la position reste suivie."""
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]

    def no_price(symbol):
        raise TimeoutError("prix")
    broker.quote = no_price
    eng._software_stop(row, broker)
    assert len(journal.open_positions()) == 1
    assert any("prix indisponible" in m for _, m in alerts)
    assert not any("fermeture impossible" in m for _, m in alerts)


def test_audit8_no_entry_when_equity_is_not_confirmed_recently(tmp_path):
    """Audit trading n° 8 : lecture du capital en panne : disjoncteurs non mesurés -> aucune
    nouvelle entrée sur cette plateforme."""
    now = {"t": 1e9}
    eng = Engine(SETTINGS, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda *_: None, clock=lambda: now["t"])
    assert "capital" in eng._engine_checks("BTCUSDT", "binance")
    eng._equity_ts["binance"] = now["t"]
    assert eng._engine_checks("BTCUSDT", "binance") is None
    now["t"] += 3 * SETTINGS.cycle_seconds
    assert "capital" in eng._engine_checks("BTCUSDT", "binance")


def test_t8_refusal_says_why_the_capital_is_not_confirmed(tmp_path):
    """23 déc. : le refus indiquait seulement « non confirmé » ; il donne maintenant l'âge de la
    dernière lecture et la cause (lecture en attente, en échec, ordre incertain)."""
    now = {"t": 1e9}
    eng = Engine(SETTINGS, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda *_: None, clock=lambda: now["t"])
    assert "jamais lu depuis le démarrage" in eng._engine_checks("BTCUSDT", "binance")
    eng._equity_ts["binance"] = now["t"]
    eng._equity_why["binance"] = "lecture 0.0000 non confirmée (nulle ou variation > 10 %)"
    now["t"] += 300
    refus = eng._engine_checks("BTCUSDT", "binance")
    assert "il y a 300 s" in refus and "non confirmée" in refus and "limite 125 s" in refus


def test_equity_alerts_are_reported_again_after_a_confirmed_reading(tmp_path):
    """23 déc. : une alerte identique n'était signalée qu'une fois pour toujours : les pannes
    suivantes de la lecture du capital restaient invisibles dans les journaux."""
    broker = FakeBroker(DATA)
    eng, _journal, _alerts = _engine(tmp_path, broker)
    eng._last_alerts["equity:binance"] = "binance : capital illisible (ancien)"
    eng._last_alerts["confirm:binance"] = "ancien"
    eng.cycle()
    assert "equity:binance" not in eng._last_alerts and "confirm:binance" not in eng._last_alerts


def test_r08_signal_age_uses_platform_time(tmp_path):
    """Testeur adverse R08 : VPS en retard de 30 min : l'âge du signal est mesuré à l'heure de
    la plateforme (signal de 40 min refusé)."""
    broker = FakeBroker(DATA)
    eng, journal, _ = _engine(tmp_path, broker)
    eng.cycle()                                     # 1re bougie mémorisée
    broker.i += 1
    close = float(DATA["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    broker.server_now = lambda: close + 40 * 60
    eng._clock = lambda: close + 10 * 60            # horloge locale en retard
    eng._decide(next(m for m in SETTINGS.markets if m.symbol == "BTCUSDT"))
    assert broker.open_calls == []
    assert eng._platform_now(broker) == close + 40 * 60


def test_r13_emergency_with_unreadable_attempts_still_closes_everything(tmp_path):
    """Testeur adverse R13 : compteur illisible : l'arrêt d'urgence ferme quand même tout."""
    import json as _json

    broker, _eng, journal, _ = _with_positions(tmp_path, n=2)
    journal.set_state("engine", _json.dumps({"emergency": True, "attempts": None,
                                             "paused": "arrêt d'urgence", "markets": {}}))
    restarted, _, _ = _engine(tmp_path, broker, journal)
    restarted.cycle()
    assert journal.open_positions() == []


def test_r11_unreadable_journal_during_cycles_does_not_flood_alerts(tmp_path):
    """Testeur adverse R11 : disque plein en cours de route : au plus une alerte « journal »
    par cycle, jamais une par écriture."""
    from test_breakers import BrokenJournal

    broker = FakeBroker(DATA)
    j = BrokenJournal(tmp_path / "data" / "tradebot_demo.db", "demo")
    eng, _, alerts = _engine(tmp_path, broker, j)
    eng.cycle()
    j.broken = True
    for _ in range(3):
        broker.i += 1
        eng.cycle()
    floods = [m for _lvl, m in alerts if "journal indisponible" in m]
    assert 1 <= len(floods) <= 3, floods


def test_audit10_a_failing_reconciliation_finding_does_not_skip_the_others(tmp_path, monkeypatch):
    """Audit trading n° 10 : un constat qui lève n'empêche pas de traiter les suivants."""
    from types import SimpleNamespace

    from tradebot import engine as engine_module

    broker, eng, _journal, alerts = _with_positions(tmp_path, n=0)
    findings = [SimpleNamespace(action="recorded", market="ETHUSDT", detail="x",
                                position_id="perdu"),
                SimpleNamespace(action="pause_market", market="SOLUSDT", detail="avoir",
                                position_id="")]
    monkeypatch.setattr(engine_module, "reconcile", lambda rows, brokers: findings)
    broker.position = lambda pid: (_ for _ in ()).throw(ValueError("stop du mauvais côté"))
    eng._reconcile()
    assert "SOLUSDT" in eng.paused and "ETHUSDT" in eng.paused
    assert any("non traité" in m for _, m in alerts)


def test_r14_emergency_requested_during_a_state_write_survives_restart(tmp_path):
    """Testeur adverse R14 : /urgence pendant l'écriture de l'état par le moteur."""
    import threading

    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    eng = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None, clock=lambda: 1e9)
    eng.request_emergency_stop("1re demande")
    in_write, go = threading.Event(), threading.Event()
    real = journal.set_state

    def slow(key, value):
        if key == "engine" and threading.current_thread().name == "moteur":
            in_write.set()
            go.wait(5)
        return real(key, value)
    journal.set_state = slow
    t = threading.Thread(target=eng._emergency_close, name="moteur")
    t.start()
    assert in_write.wait(5)
    asker = threading.Thread(target=eng.request_emergency_stop, args=("Telegram",))
    asker.start()
    go.set()
    t.join(5)
    asker.join(5)
    restarted = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None,
                       clock=lambda: 1e9)
    assert restarted.control["emergency"] is True


# --- décisions A2, A3, A4 (acceptées le 2026-11-06, confirmées le 2026-11-09) -------------------

def test_decision_a2_risk_uses_the_platform_capital_only():
    """A2 : 1 % du capital de la plateforme qui passe l'ordre, jamais du total."""
    from types import SimpleNamespace

    eng = Engine(SETTINGS, None, connectors={}, alert=lambda *_: None)
    market = next(m for m in SETTINGS.markets if m.symbol == "BTCUSDT")
    sig = SimpleNamespace(side="buy", entry=100.0, stop=95.0, target=120.0)
    broker = SimpleNamespace(quote=lambda s: (99.95, 100.0), min_qty=lambda s: 0.0)
    eng.equity = {"binance": 1000.0, "capital": 1000.0}
    alone, _ = eng._size(market, broker, sig)
    eng.equity["capital"] = 1_000_000.0                  # l'autre plateforme ne compte pas
    assert eng._size(market, broker, sig)[0] == pytest.approx(alone)
    risk = alone * (100.0 - 95.0) / 1000.0 * 100
    assert risk <= SETTINGS.risk.risk_per_trade_pct + 1e-9


def test_decision_a3_rules_are_per_platform(tmp_path):
    """A3 conservée avec D2 : la règle 1 de Binance met en pause les marchés Binance, jamais
    ceux de Capital.com ; aucune position n'est fermée."""
    broker, eng, journal, _ = _with_positions(tmp_path, n=1)
    eng._breaker_events("binance", ["regle1"])
    assert eng.auto_causes("ETHUSDT", "binance") and eng.auto_causes("BTCUSDT", "binance")
    assert eng.auto_causes("EURUSD", "capital") == []
    assert broker.pos["u0"]["closed"] is False


def test_decision_a4_gold_counts_as_forex_and_closes_for_the_weekend():
    """A4 : l'or compte dans les 2 positions forex et respecte la fermeture du week-end."""
    from tradebot.risk.breakers import Breakers

    br = Breakers(SETTINGS.risk, clock=lambda: 1e9)
    rows = [{"platform": "capital", "market": "EURUSD"},
            {"platform": "capital", "market": "GOLD"}]
    assert "forex" in br.can_enter("capital", rows, 0)
    assert br.can_enter("binance", rows, 0) is None


# --- garde-fou de rentabilité (demande du 2026-11-10) ---------------------------------------------

def test_live_mode_only_trades_markets_validated_ok(tmp_path):
    """En RÉEL : marché « A_REVOIR », absent ou fichier manquant -> aucune entrée."""
    import json as _json

    live = en_reel(SETTINGS, tmp_path)
    eng = Engine(live, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda *_: None, clock=lambda: 1e9)
    eng._equity_ts["binance"] = 1e9
    eng.validation_path = str(tmp_path / "validation.json")
    assert "absente" in eng._engine_checks("BTCUSDT", "binance")          # pas de fichier
    (tmp_path / "validation.json").write_text(
        _json.dumps({"BTCUSDT": "A_REVOIR", "ETHUSDT": "OK"}), encoding="utf-8")
    assert "A_REVOIR" in eng._engine_checks("BTCUSDT", "binance")
    assert eng._engine_checks("ETHUSDT", "binance") is None


def test_demo_mode_keeps_trading_non_validated_markets(tmp_path):
    """En DÉMO (argent fictif), tous les marchés continuent pour accumuler des preuves."""
    eng = Engine(SETTINGS, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda *_: None, clock=lambda: 1e9)
    eng._equity_ts["binance"] = 1e9
    eng.validation_path = str(tmp_path / "absent.json")
    assert eng._engine_checks("BTCUSDT", "binance") is None


# --- analyse de chaque trade perdant (demande du 2026-11-10) -------------------------------------

def test_each_losing_trade_is_analysed_saved_and_sent(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]
    broker.exit_price = lambda pid: row["entry"] * 0.98
    eng._record_close(row, broker, "stop/objectif plateforme")
    msgs = [m for lvl, m in alerts if m.startswith("🔍 Analyse de la perte")]
    assert len(msgs) == 1
    assert "Pourquoi" in msgs[0] and "Comment l'éviter" in msgs[0] and "Sources" in msgs[0]
    from tradebot.analysts.loss_review import STATE_PREFIX
    [saved] = journal.states_with_prefix(STATE_PREFIX)
    assert '"market": "ETHUSDT"' in saved


def test_winning_trade_is_not_analysed(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]
    broker.exit_price = lambda pid: row["entry"] * 1.05
    eng._record_close(row, broker, "objectif")
    assert not any(m.startswith("🔍") for _, m in alerts)


def test_m4b_equity_is_not_judged_while_an_order_is_uncertain(tmp_path):
    """M4-b : achat incertain = capital faussé : aucun disjoncteur évalué, entrées refusées."""
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    seen = eng._equity_ts.get("binance")
    journal.save_order(client_id="BTCUSDT-9", platform="binance", market="BTCUSDT", side="buy",
                       qty=0.001, status="uncertain", stop=1.0, target=1e6, strategy="x")
    broker.equity = lambda: 1.0                       # chute fictive pendant l'incertitude
    eng._read_equity()
    assert eng._equity_ts.get("binance") == seen      # rien de retenu
    assert not eng.breakers.safety_stopped("binance")
    assert any("capital non évalué" in m for _, m in alerts)


def test_p2_non_usd_account_is_converted_not_paused():
    """P2 du CDC : conversion possible -> aucune pause, simple information."""
    class EurBroker:
        account_currency = "EUR"

        def usd_rate(self, cur):
            return 1.08

    alerts = []
    eng = Engine(SETTINGS.model_copy(update={"mode": "live"}), None,
                 connectors={"capital": EurBroker},
                 alert=lambda lvl, msg: alerts.append((lvl, msg)), clock=lambda: 1e9)
    eng._connect(int(1e9))
    assert eng.paused == {}
    assert any(lvl == "info" and "converti" in msg for lvl, msg in alerts)


# --- stop suiveur (P2 du cahier des charges) ------------------------------------------------------

class TrailBroker:
    def __init__(self):
        self.price, self.updates, self.closed = 100.0, [], False

    def quote(self, symbol):
        return self.price, self.price + 0.01

    def candles(self, symbol, limit=3):          # clôture de la dernière bougie = prix
        return pd.DataFrame({"ts": [0], "close_ts": [3600], "open": [self.price],
                             "high": [self.price], "low": [self.price],
                             "close": [self.price], "volume": [1.0]})

    def update_stop(self, pid, new):
        self.updates.append(new)
        return "replaced"

    def position(self, pid):                     # OCO reposé : nouvel identifiant
        return {"oco_id": f"oco-{len(self.updates)}"}


def test_trailing_stop_moves_to_break_even_at_1r_then_follows_and_never_goes_back(tmp_path):
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    journal.open_position("t1", "binance", "BTCUSDT", "buy", 1.0, 100.0, 98.0, 110.0,
                          client_id="BTCUSDT-1", strategy="breakout")
    eng = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None, clock=lambda: 1e9)
    b = TrailBroker()
    row = journal.open_positions()[0]
    b.price = 101.0                                    # +0,5 R : rien
    eng._trail(row, b)
    assert b.updates == []
    b.price = 102.0                                    # +1 R : stop au prix d'entrée
    eng._trail(row, b)
    assert b.updates == [pytest.approx(100.0)] and journal.open_positions()[0]["stop"] == 100.0
    b.price = 105.0                                    # +2,5 R : stop à 103 (1 R sous 105)
    eng._trail(journal.open_positions()[0], b)
    assert b.updates[-1] == pytest.approx(103.0)
    b.price = 104.0                                    # repli : le stop ne recule jamais
    eng._trail(journal.open_positions()[0], b)
    assert len(b.updates) == 2 and journal.open_positions()[0]["stop"] == pytest.approx(103.0)
    restarted = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None,
                       clock=lambda: 1e9)                # R initial gardé au redémarrage
    b.price = 106.0
    restarted._trail(journal.open_positions()[0], b)
    assert b.updates[-1] == pytest.approx(104.0)


def test_trailing_stop_saves_the_new_oco_reference(tmp_path):
    """Audit sécu n° 4 : OCO reposé par le stop suiveur -> son identifiant est journalisé
    (sinon, au redémarrage, l'ancien OCO annulé mettrait le marché en pause)."""
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    journal.open_position("t1", "binance", "BTCUSDT", "buy", 1.0, 100.0, 98.0, 110.0,
                          client_id="BTCUSDT-1", strategy="breakout")
    eng = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None, clock=lambda: 1e9)
    b = TrailBroker()
    b.position = lambda pid: {"id": pid, "oco_id": "BTCUSDT-1-o2"}
    b.price = 102.0
    eng._trail(journal.open_positions()[0], b)
    assert journal.position("t1")["protection_ref"] == "BTCUSDT-1-o2"


def test_m4b_pause_of_breakers_is_limited_to_30_minutes(tmp_path):
    """Audit du 18 nov. : un ordre incertain ne masque jamais les disjoncteurs plus de 30 min."""
    now = {"t": 1e9}
    journal = Journal(tmp_path / "tradebot_demo.db", "demo", clock=lambda: now["t"])
    broker = FakeBroker(DATA)
    eng = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                 alert=lambda *_: None, clock=lambda: now["t"])
    eng._connect(int(now["t"]))
    journal.save_order(client_id="BTCUSDT-9", platform="binance", market="BTCUSDT", side="buy",
                       qty=0.001, status="uncertain", stop=1.0, target=1e6, strategy="x")
    eng._read_equity()
    assert "binance" not in eng._equity_ts                # jugement suspendu
    now["t"] += 31 * 60
    eng._read_equity()
    assert eng._equity_ts["binance"] == now["t"]          # de nouveau évalué


def test_trailing_stop_never_applies_to_mean_reversion(tmp_path):
    """CDC §11 et mesure du 18 nov. : stop suiveur réservé à la cassure et à la tendance."""
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    journal.open_position("m1", "binance", "SOLUSDT", "buy", 1.0, 100.0, 98.0, 110.0,
                          client_id="SOLUSDT-1", strategy="mean_reversion")
    eng = Engine(SETTINGS, journal, connectors={}, alert=lambda *_: None, clock=lambda: 1e9)
    b = TrailBroker()
    b.price = 105.0
    eng._trail(journal.open_positions()[0], b)
    assert b.updates == []


def test_news_source_alert_only_after_two_missed_refreshes(tmp_path):
    """23 nov. : un échec isolé d'une source d'actualité n'alerte plus (connexion instable) ;
    l'alerte part si la source manque 2 rafraîchissements de suite."""
    alerts = []
    eng = Engine(SETTINGS, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda lvl, msg: alerts.append(msg), clock=lambda: 1e9)

    class News:
        errors = {"https://a.example/rss": "ConnectError: panne"}
        failures = {"https://a.example/rss": 1}

        def refresh(self, background=False):
            return None
    eng.news = News()
    eng._refresh_news()
    assert not [m for m in alerts if "a.example" in m]
    eng.news.failures = {"https://a.example/rss": 2}
    eng._refresh_news()
    assert [m for m in alerts if "a.example" in m and "indisponible" in m]


def test_emergency_also_closes_robot_positions_missing_from_the_journal(tmp_path):
    """Audit trading du 30 nov. : l'arrêt d'urgence ne fermait que les positions du journal.
    Une position DU ROBOT suivie par la plateforme mais absente du journal (écriture refusée)
    est désormais fermée aussi, et l'arrêt n'est déclaré terminé qu'ensuite."""
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    broker._create("orphan", "SOLUSDT", "buy", 1.0, 1.0, 1e6)       # jamais journalisée
    eng.request_emergency_stop("test")
    eng.cycle()
    assert broker.pos["orphan"]["closed"] is True and broker.pos["u0"]["closed"] is True
    assert eng.control["emergency"] is False
    assert any("absente du journal" in msg for _, msg in alerts)


def test_emergency_is_not_finished_while_an_orphan_cannot_be_closed(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path, n=0)
    broker._create("orphan", "SOLUSDT", "buy", 1.0, 1.0, 1e6)
    real_close = broker.close_position

    def refuse(pid):
        if pid == "orphan":
            raise ConnectionError("panne")
        real_close(pid)
    broker.close_position = refuse
    eng.request_emergency_stop("test")
    eng.cycle()
    assert eng.control["emergency"] is True                  # nouvel essai au prochain cycle


def test_real_crash_during_an_uncertain_order_still_triggers_the_safety_stop(tmp_path):
    """Audit trading du 30 nov. : pendant un ordre incertain, la baisse n'était plus mesurée.
    Elle l'est sur une borne haute (capital lu + valeur de l'ordre) : une vraie chute de 50 %
    confirmée sur 2 lectures déclenche l'arrêt de sécurité."""
    broker = FakeBroker(DATA)
    equity = {"v": 10_000.0}
    broker.equity = lambda: equity["v"]
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    journal.save_order(client_id="BTCUSDT-9", platform="binance", market="BTCUSDT", side="buy",
                       qty=0.001, status="uncertain", stop=1.0, target=1e6, strategy="x")
    equity["v"] = 5_000.0
    eng._read_equity()
    assert not eng.breakers.floor_reached("binance")          # une seule lecture : attendre
    eng._read_equity()
    assert eng.breakers.floor_reached("binance")
    assert any("PLANCHER" in m for _, m in alerts)


def test_uncertain_buy_value_prevents_a_false_safety_stop(tmp_path):
    """La borne haute compte la valeur de l'achat incertain : un capital lu bas parce que
    l'achat (non compté) a été exécuté ne déclenche rien."""
    broker = FakeBroker(DATA)
    equity = {"v": 10_000.0}
    broker.equity = lambda: equity["v"]
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    price = max(broker.quote("BTCUSDT"))
    qty = 2_500.0 / price                                   # achat de 2 500 non compté
    journal.save_order(client_id="BTCUSDT-9", platform="binance", market="BTCUSDT", side="buy",
                       qty=qty, status="uncertain", stop=1.0, target=1e6, strategy="x")
    equity["v"] = 7_500.0                                   # lu : -25 %, réel : inchangé
    for _ in range(3):
        eng._read_equity()
    assert not eng.breakers.floor_reached("binance")
    assert not [c for c in eng.pause_causes() if c["origin"] in ("règle 1", "plancher")]


# --- décision D2 : règle 3 (hausse) et ouverture forcée -----------------------------------------

def test_rule_3_suggests_and_applies_only_after_validation(tmp_path):
    """+10 % : suggestions envoyées, RIEN d'exécuté ; après validation, le moteur déplace le
    stop au cycle suivant (jamais en arrière)."""
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]
    moved = []
    broker.update_stop = lambda pid, new: (moved.append((pid, new)), "replaced")[1]
    price = row["entry"] * 1.12
    broker.quote = lambda symbol: (price, price * 1.0001)
    eng._check_gains()
    sugg = eng.suggestions()
    assert {s["kind"] for s in sugg} == {"stop_entree", "resserrer", "conserver"}
    assert moved == [] and any("RÈGLE 3" in m for _, m in alerts)
    eng._check_gains()                                   # une seule fois par position
    assert len(eng.suggestions()) == len(sugg)
    sid = next(s["id"] for s in sugg if s["kind"] == "stop_entree")
    assert "prochain cycle" in eng.validate_suggestion(sid)
    assert moved == []                                   # rien avant le cycle du moteur
    eng._process_requests()
    assert moved == [(row["id"], row["entry"])]
    assert journal.open_positions()[0]["stop"] == row["entry"]
    assert eng.suggestions() == []


def test_keep_suggestion_changes_nothing(tmp_path):
    broker, eng, journal, alerts = _with_positions(tmp_path, n=1)
    row = journal.open_positions()[0]
    broker.update_stop = lambda pid, new: pytest.fail("aucun stop ne doit bouger")
    price = row["entry"] * 1.2
    broker.quote = lambda symbol: (price, price)
    eng._check_gains()
    sid = next(s["id"] for s in eng.suggestions() if s["kind"] == "conserver")
    eng.validate_suggestion(sid)
    eng._process_requests()
    assert eng.suggestions() == [] and journal.open_positions()[0]["stop"] == row["stop"]


def test_forced_open_during_a_pause_respects_limits_and_keeps_the_pause(tmp_path):
    """/ouvrir pendant une pause : ouverture avec stop chez la plateforme, la pause reste
    active ; les limites (position déjà ouverte) s'appliquent toujours."""
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    eng.cycle()
    eng.pause_entries("tableau de bord")
    eng._breaker_events("binance", ["regle1"])
    assert "prochain cycle" in eng.request_forced_open("BTCUSDT", "buy")
    eng._process_requests()
    rows = journal.open_positions()
    assert [r["market"] for r in rows] == ["BTCUSDT"] and rows[0]["stop"] < rows[0]["entry"]
    assert eng.control["paused"] == "tableau de bord" and eng.auto_causes("ETHUSDT", "binance")
    assert any("OUVERTURE FORCÉE" in m for _, m in alerts)
    eng.request_forced_open("BTCUSDT", "buy")             # 2e fois : déjà ouverte -> refus
    eng._process_requests()
    assert len(journal.open_positions()) == 1
    assert any("position déjà ouverte" in m for _, m in alerts)


def test_forced_open_refuses_a_short_on_binance_spot_and_during_an_emergency(tmp_path):
    broker = FakeBroker(DATA)
    eng, journal, alerts = _engine(tmp_path, broker)
    assert "non permis" in eng.request_forced_open("BTCUSDT", "sell")
    assert "inconnu" in eng.request_forced_open("DOGEUSDT", "buy")
    eng.request_emergency_stop("test")
    assert "arrêt d'urgence" in eng.request_forced_open("BTCUSDT", "buy")


# --- validation du propriétaire (14 déc.) : rien ne s'ouvre sans son clic ----------------------

def _proposing_engine(tmp_path):
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    eng = Engine(_with_validation(True), journal, connectors={"binance": lambda: broker},
                 alert=lambda *_: None,
                 clock=lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    for _ in range(300):
        eng.cycle()
        if eng.proposals():
            return broker, eng
        broker.i += 1
    raise AssertionError("aucune proposition")


def test_owner_validation_opens_nothing_without_a_click(tmp_path):
    broker, eng = _proposing_engine(tmp_path)
    eng.cycle()
    assert broker.open_calls == [] and CONFIG.engine.owner_validation is True
    prop = eng.proposals()[0]
    assert prop["stop"] < prop["entry"] < prop["target"] and prop["qty"] > 0


def test_validated_proposal_opens_once_with_its_stop(tmp_path):
    broker, eng = _proposing_engine(tmp_path)
    prop = eng.proposals()[0]
    eng.validate_proposal(prop["id"])
    eng.validate_proposal(prop["id"])                   # double clic
    eng.cycle()
    eng.cycle()
    assert len(broker.open_calls) == 1
    [pos] = broker.pos.values()
    assert pos["symbol"] == prop["market"] and pos["stop"] == prop["stop"]
    assert eng.proposals() == [] or eng.proposals()[0]["id"] != prop["id"]


def test_proposal_refused_when_paused_ignored_or_expired(tmp_path):
    broker, eng = _proposing_engine(tmp_path)
    first = eng.proposals()[0]["id"]
    eng.validate_proposal(first)
    eng.pause_entries()
    eng.cycle()
    assert broker.open_calls == []                       # en pause : refusée
    eng.resume_entries()
    broker, eng = _proposing_engine(tmp_path / "b")
    pid = eng.proposals()[0]["id"]
    eng.reject_proposal(pid)
    assert all(p["id"] != pid for p in eng.proposals())
    broker, eng = _proposing_engine(tmp_path / "c")
    pid = eng.proposals()[0]["id"]
    broker.i += 2                                        # deux bougies plus tard
    assert "expirée" in eng.validate_proposal(pid)
    assert broker.open_calls == []


def test_unvalidated_market_is_proposed_with_a_warning_in_live(tmp_path):
    """14 déc. : en réel, le verdict n'empêche plus la proposition mais doit être affiché."""
    broker = FakeBroker(DATA)
    live = en_reel(_with_validation(True), tmp_path)
    journal = Journal(tmp_path / "tradebot_live.db", "live")
    eng = Engine(live, journal, connectors={"binance": lambda: broker},
                 alert=lambda *_: None,
                 clock=lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    eng.validation_path = tmp_path / "absent.json"
    for _ in range(300):
        eng.cycle()
        if eng.proposals():
            break
        broker.i += 1
    assert "validation historique" in eng.proposals()[0]["warning"]
    assert broker.open_calls == []


def test_autonomy_button_trades_alone_then_gives_back_control(tmp_path):
    broker, eng = _proposing_engine(tmp_path)
    assert eng.autonomous() is False
    eng.set_autonomous(True)
    assert eng.proposals() == []                         # propositions en attente retirées
    for _ in range(300):
        broker.i += 1
        eng.cycle()
        if broker.open_calls:
            break
    assert broker.open_calls                             # ouvre seul, stop posé
    assert all(p["stop"] > 0 for p in broker.pos.values())
    eng.set_autonomous(False)
    assert eng.manual()


def test_autonomy_is_kept_after_restart_and_cut_by_emergency_stop(tmp_path):
    broker, eng = _proposing_engine(tmp_path)
    eng.set_autonomous(True)
    again = Engine(_with_validation(True), eng.journal, connectors={}, alert=lambda *_: None)
    assert again.autonomous() is True
    again.request_emergency_stop()
    assert again.autonomous() is False
    assert "refusé" in again.set_autonomous(True)


def test_autonomous_robot_opens_every_market_with_its_stop_in_live(tmp_path):
    live = en_reel(_with_validation(True), tmp_path)
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_live.db", "live")
    eng = Engine(live, journal, connectors={"binance": lambda: broker}, alert=lambda *_: None,
                 clock=lambda: broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1])
    eng.validation_path = tmp_path / "absent.json"
    eng.set_autonomous(True)
    for _ in range(300):
        eng.cycle()
        if broker.open_calls:
            break
        broker.i += 1
    # décision du propriétaire (14 déc.) : en autonomie, la validation ne bloque plus
    assert broker.open_calls and eng.proposals() == []
    assert all(pos["stop"] > 0 for pos in broker.pos.values())


def test_opening_alert_gives_entry_stop_and_target(tmp_path):
    """28 déc. (propriétaire) : l'alerte d'ouverture (Telegram) donne le prix d'entrée, le stop et l'objectif."""
    broker = FakeBroker(DATA)
    eng, _journal, alerts = _engine(tmp_path, broker)
    for _ in range(500):
        eng.cycle()
        broker.i += 1
        if broker.open_calls:
            break
    assert broker.open_calls, "le scénario doit produire une entrée"
    ouvertures = [m for _lvl, m in alerts if "position ouverte" in m]
    assert ouvertures
    msg = ouvertures[0]
    assert "achat" in msg or "vente" in msg
    assert "entrée ≈ " in msg and "stop " in msg and "objectif " in msg
