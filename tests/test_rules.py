"""Règles automatiques de pause (décision D2, 30 nov.) : calculs purs, données simulées."""
import numpy as np
import pandas as pd

from tradebot.risk import rules

H = 3600
T0 = 1_790_000_000 - 1_790_000_000 % 86_400      # minuit UTC


def _candles(closes, start=T0, spread=0.2):
    closes = np.asarray(closes, dtype=float)
    ts = start + np.arange(len(closes)) * H
    return pd.DataFrame({"ts": ts, "close_ts": ts + H, "open": closes, "high": closes + spread,
                         "low": closes - spread, "close": closes, "volume": 1.0})


def test_decline_that_continues_keeps_the_pause():
    """Chute qui continue : nouveaux plus bas, prix sous la moyenne qui descend."""
    df = _candles(np.linspace(100, 80, 60))
    stopped, why = rules.decline_stopped(df, 6, 20, 3)
    assert stopped is False and "NOUVEAU plus bas" in why


def test_decline_that_stopped_lifts_the_pause():
    """Chute puis plancher et reprise : plus de nouveau plus bas, prix au-dessus d'une
    moyenne qui ne descend plus."""
    closes = list(np.linspace(100, 80, 30)) + [80] * 15 + list(np.linspace(80, 84, 20))
    stopped, why = rules.decline_stopped(_candles(closes), 6, 20, 3)
    assert stopped is True, why


def test_a_simple_bounce_inside_a_fall_is_not_a_stop():
    """Rebond de 2 bougies au milieu d'une chute : la moyenne descend encore -> pause."""
    closes = list(np.linspace(100, 80, 50)) + [83, 84]
    assert rules.decline_stopped(_candles(closes), 6, 20, 3)[0] is False


def test_not_enough_data_stays_paused():
    assert rules.decline_stopped(_candles([100] * 10), 6, 20, 3)[0] is False


def test_three_daily_closes_down_in_a_row():
    """Règle 2 : 4 jours terminés, 3 clôtures en baisse d'affilée ; le jour en cours (non
    terminé) ne compte pas."""
    day = [100.0] * 24
    closes = day + [99.0] * 24 + [98.0] * 24 + [97.0] * 24 + [150.0] * 5
    df = _candles(closes)
    now = T0 + 4 * 86_400 + 5 * H
    daily = rules.daily_closes(df, now)
    assert [c for _, c in daily] == [100.0, 99.0, 98.0, 97.0]
    assert rules.down_streak(daily) == 3


def test_a_flat_day_breaks_the_streak():
    assert rules.down_streak([("a", 100.0), ("b", 99.0), ("c", 99.0), ("d", 98.0)]) == 1
    assert rules.down_streak([("a", 100.0)]) == 0


def test_equity_daily_closes_use_the_last_point_of_each_day():
    pts = [{"ts": T0 + 100, "value": 1000.0}, {"ts": T0 + 80_000, "value": 990.0},
           {"ts": T0 + 86_400 + 10, "value": 980.0}, {"ts": T0 + 2 * 86_400 + 5, "value": 1.0}]
    assert rules.equity_daily_closes(pts, T0 + 2 * 86_400 + 60) == [
        (pd.to_datetime(T0, unit="s").strftime("%Y-%m-%d"), 990.0),
        (pd.to_datetime(T0 + 86_400, unit="s").strftime("%Y-%m-%d"), 980.0)]


def test_gain_of_a_buy_and_of_a_sell():
    assert rules.gain_pct("buy", 100.0, 110.0) == 10.0
    assert rules.gain_pct("sell", 100.0, 90.0) == 10.0
    assert rules.gain_pct("sell", 100.0, 110.0) == -10.0


def test_causes_match_their_market_or_the_whole_platform():
    cs = [rules.make_cause(rules.REGLE1, "binance", "BTCUSDT", "x", T0),
          rules.make_cause(rules.PLANCHER, "capital", rules.ALL_MARKETS, "y", T0)]
    assert [c["origin"] for c in rules.matching(cs, "binance", "BTCUSDT")] == [rules.REGLE1]
    assert rules.matching(cs, "binance", "ETHUSDT") == []
    assert [c["origin"] for c in rules.matching(cs, "capital", "GOLD")] == [rules.PLANCHER]
    assert all(rules.valid_cause(c) for c in cs) and not rules.valid_cause({"origin": 1})
    assert rules.AUTO_LIFT == {rules.REGLE1, rules.REGLE2}
