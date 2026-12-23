"""Étapes V3 (19 déc.) : mesure en R, suspension, mode ombre, verrou du réel, code PIN."""
from test_engine_integration import SETTINGS, FakeBroker, _engine, _market_data

from tradebot import performance
from tradebot.analysts.base import Advisor, Verdict, run_chain
from tradebot.interfaces.telegram_bot import Commands

OWNER = 42


def _built(tmp_path):
    symbols = [m.symbol for m in SETTINGS.markets if m.platform == "binance"]
    broker = FakeBroker({s: _market_data(i) for i, s in enumerate(symbols)})
    engine, _journal, _alerts = _engine(tmp_path, broker)
    engine.pipeline_path = tmp_path / "pipeline.json"
    return engine, broker


def test_closing_a_position_records_r_mae_mfe(tmp_path):
    engine, broker = _built(tmp_path)
    row = {"id": "p1", "platform": "binance", "market": "BTCUSDT", "side": "buy", "qty": 2.0,
           "entry": 100.0, "stop": 95.0, "target": 110.0, "client_id": "c1",
           "strategy": "breakout"}
    engine._track(row, broker, price=97.0)                    # pire moment
    engine._track(row, broker, price=108.0)                   # meilleur moment
    engine._j("set_state", "expected:c1", "99.0")
    engine._record_stats(row, broker, exit_price=105.0, pnl=10.0)
    [s] = engine.journal.trade_stats()
    assert s["r_multiple"] == 1.0 and s["mae_r"] == -0.6 and s["mfe_r"] == 1.6
    assert s["slippage_r"] == 0.2


def test_drawdown_in_r_suspends_and_reactivation_needs_a_note(tmp_path):
    engine, _ = _built(tmp_path)
    for n in range(11):
        engine.journal.save_trade_stats(f"p{n}", "BTCUSDT", "breakout", 1.0, -1.0, -1.0, 0.0,
                                        None)
    engine._check_suspension("breakout", "BTCUSDT")
    assert "breakout@BTCUSDT" in engine.suspensions()
    assert "suspendue" in engine._strategy_block("BTCUSDT")
    assert engine._strategy_block("ETHUSDT") is None          # autre stratégie
    assert "note" in engine.reactivate_strategy("breakout", "")
    engine.reactivate_strategy("breakout", "vérifiée à la main")
    assert engine.suspensions() == {}


def test_losses_on_one_market_do_not_suspend_the_same_strategy_elsewhere(tmp_path):
    engine, _ = _built(tmp_path)
    same = [m.symbol for m in engine.settings.markets if m.strategy == "breakout"]
    other = next(s for s in same if s != "BTCUSDT")
    for n in range(11):
        engine.journal.save_trade_stats(f"p{n}", "BTCUSDT", "breakout", 1.0, -1.0, -1.0, 0.0,
                                        None)
    engine._check_suspension("breakout", "BTCUSDT")
    assert "suspendue" in engine._strategy_block("BTCUSDT")
    assert engine._strategy_block(other) is None
    # la suspension manuelle de la stratégie entière coupe toujours tous ses marchés
    engine.suspend_strategy("Breakout", "demande du propriétaire")
    assert "suspendue" in engine._strategy_block(other)
    engine.reactivate_strategy("breakout", "vérifiée à la main")
    assert engine.suspensions() == {}


def test_envelope_never_loosens_the_fixed_limit():
    assert performance.breach([-1.0] * 11, {"baisse_max_p95_r": 50}, 10.0)
    assert performance.breach([-1.0] * 6, {"baisse_max_p95_r": 5}, 10.0)
    assert not performance.breach([-1.0] * 6, None, 10.0)


def test_shadow_advisor_never_blocks_and_chain_continues():
    class No(Advisor):
        name = "ia"

        def review(self, ctx):
            return Verdict(self.name, True, "refus")

    class Yes(Advisor):
        name = "risques"

        def review(self, ctx):
            return Verdict(self.name, False)

    verdicts = run_chain([No(), Yes()], None, live=True, shadow={"ia"})
    assert [v.shadow for v in verdicts] == [True, False] and not verdicts[-1].blocked


def test_real_money_lock_refuses_non_admissible(tmp_path):
    engine, _ = _built(tmp_path)
    assert engine._strategy_block("BTCUSDT") is None          # verrou désactivé par défaut
    engine.settings = SETTINGS.model_copy(update={
        "mode": "live",
        "engine": SETTINGS.engine.model_copy(update={"require_admissible": True})})
    assert "non admissible" in engine._strategy_block("BTCUSDT")


def test_emergency_stop_asks_for_the_code(tmp_path):
    engine, _ = _built(tmp_path)
    commands = Commands(engine, OWNER, pin="4821")
    assert "Code requis" in commands.handle(OWNER, "/urgence")[0]
    assert "Code requis" in commands.handle(OWNER, "/urgence 0000")[0]
    assert "ARRÊT D'URGENCE" in commands.handle(OWNER, "/urgence 4821")[0]
    assert "breakout" in commands.handle(OWNER, "/strategies")[0]
    assert commands.handle(OWNER, "/risque") and commands.handle(OWNER, "/conseillers")

# --- 21 déc. : revue quant, étapes 2 et 3 -------------------------------------------------------

def test_config_real_guards_follow_the_owner_decision_of_22_dec():
    """22 déc. (DÉCISION DU PROPRIÉTAIRE, risque accepté) : le réel n'exige plus l'admissibilité V3
    ni le socle ; le verrou qui reste est la perte totale maximale. Remettre `true` re-verrouille."""
    from tradebot.settings import load_settings

    cfg = load_settings("config/config.yaml", env={}).engine
    assert cfg.require_admissible is False and cfg.socle_requis is False
    assert 0 < cfg.perte_totale_max_usd <= 10


def test_engine_certifies_a_movement_only_without_position_or_recent_trade(tmp_path):
    """Étape 3 : sinon un gain, une perte ou un stop passerait pour un dépôt ou un retrait."""
    from tradebot.engine import Engine
    from tradebot.journal import Journal

    eng = Engine(SETTINGS, Journal(tmp_path / "tradebot_demo.db", "demo"), connectors={},
                 alert=lambda *_: None, clock=lambda: 1e9)
    assert eng._movement_ok("binance") is True
    eng._open_rows = lambda: [{"platform": "binance"}]             # position ouverte
    assert eng._movement_ok("binance") is False
    eng._open_rows = lambda: []                                    # tout juste fermée
    assert eng._movement_ok("binance") is False
    assert eng._movement_ok("binance") is True
    eng._j = lambda *_: [{"platform": "binance"}]                  # trade depuis la lecture
    assert eng._movement_ok("binance") is False
