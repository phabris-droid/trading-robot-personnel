"""Protections ajoutées par le CDC V3 (19 déc.) : semaine, groupes, devises, baisse du compte."""
from datetime import UTC, datetime

import pandas as pd

from tradebot.analysts.base import AdvisorContext
from tradebot.analysts.risk_analyst import RiskAnalyst
from tradebot.risk.breakers import Breakers
from tradebot.settings import load_settings

SETTINGS = load_settings("config/config.yaml", env={})
MONDAY = datetime(2026, 11, 9, 10, 0, tzinfo=UTC).timestamp()
DAY = 86_400


def test_weekly_loss_pauses_until_next_monday():
    clock = {"now": MONDAY}
    br = Breakers(SETTINGS.risk, clock=lambda: clock["now"])
    br.update_equity("binance", 100.0)
    for day, equity in enumerate((97.5, 95.5, 93.9), start=1):     # moins de 3 % par jour
        clock["now"] = MONDAY + day * DAY
        events = br.update_equity("binance", equity)
    assert "pause_semaine" in events
    clock["now"] = MONDAY + 4 * DAY                                 # nouveau jour, même semaine
    br.update_equity("binance", 93.9)
    assert "perte de la semaine" in br.can_enter("binance", [], 0)
    assert br.can_enter("binance", [], 0, forced=True) is None
    clock["now"] = MONDAY + 7 * DAY
    assert "reprise_semaine" in br.update_equity("binance", 93.9)
    assert br.can_enter("binance", [], 0) is None


def test_size_is_reduced_as_the_account_falls():
    br = Breakers(SETTINGS.risk, clock=lambda: MONDAY)
    br.update_equity("binance", 100.0)
    assert br.size_multiplier("binance") == 1.0
    br.update_equity("binance", 94.0)
    assert br.size_multiplier("binance") == 0.75
    br.update_equity("binance", 89.0)
    br.update_equity("binance", 89.0)
    assert br.size_multiplier("binance") == 0.5


def _ctx(symbol, platform, side="buy", risk=1.0, rows=()):
    return AdvisorContext(symbol=symbol, platform=platform, strategy="breakout", side=side,
                          entry=100, stop=99, target=102, now=MONDAY, candles=pd.DataFrame(),
                          equity=1000.0, open_rows=list(rows), risk_pct=risk)


def _row(market, platform, side="buy", risk_usd=10.0):
    return {"market": market, "platform": platform, "side": side, "entry": 100.0,
            "stop": 100.0 - risk_usd, "qty": 1.0}


def _analyst():
    return RiskAnalyst(SETTINGS.analysts.risk)


def test_crypto_group_risk_is_capped_at_2_pct():
    rows = [_row("BTCUSDT", "binance")]                             # 1 % déjà engagé
    assert _analyst()._group_risk(_ctx("ETHUSDT", "binance", rows=rows)) is None
    v = _analyst()._group_risk(_ctx("ETHUSDT", "binance", risk=1.5, rows=rows))
    assert v.blocked and "crypto" in v.reason


def test_net_dollar_risk_is_capped_but_a_hedge_is_allowed():
    rows = [_row("EURUSD", "capital", risk_usd=20.0)]               # 2 % contre le dollar
    v = _analyst()._currency_risk(_ctx("GBPUSD", "capital", rows=rows))
    assert v.blocked and "USD" in v.reason
    assert _analyst()._currency_risk(_ctx("GBPUSD", "capital", side="sell", rows=rows)) is None
