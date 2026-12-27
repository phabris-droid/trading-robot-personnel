"""Rapatriement Earn flexible -> Spot (27 déc. 2026, DÉCISION DU PROPRIÉTAIRE).

Le robot remet lui-même sur le Spot l'argent d'Earn flexible (USDT/USDC), de son compte seulement,
jusqu'à un plafond, sans aucun retrait possible. Réseau entièrement simulé (respx) ; aucun test ne
touche un vrai compte."""
import inspect

import httpx
import pytest
import respx

from tradebot.brokers import binance as binance_module
from tradebot.brokers.base import BrokerError, OrderUncertain
from tradebot.brokers.binance import EP_EARN_POSITION, EP_EARN_REDEEM, BinanceSpot
from tradebot.engine import EARN_REDEEM_PAUSE_S, Engine
from tradebot.journal import Journal
from tradebot.settings import load_settings

from binance_data import DEMO, EXCHANGE_INFO, LIVE

NOW = 1_700_000_000.0
SETTINGS = load_settings("config/config.yaml", env={})


def _row(asset="USDT", total="48.44000000", product="USDT001", can_redeem=True):
    return {"asset": asset, "totalAmount": total, "productId": product, "canRedeem": can_redeem,
            "latestAnnualPercentageRate": "0.02", "autoSubscribe": True}


# --- connecteur --------------------------------------------------------------------------------------

@pytest.fixture
def mock():
    with respx.mock(assert_all_called=False) as m:
        m.get(host=DEMO, path="/api/v3/exchangeInfo").respond(json=EXCHANGE_INFO)
        yield m


@pytest.fixture
def bn():
    return BinanceSpot("cle", "secret-de-test", f"https://{DEMO}", f"https://{LIVE}", 0.5,
                       client=httpx.Client(), sleep=lambda _s: None, clock=lambda: NOW,
                       symbols=["BTCUSDT"])


def test_earn_positions_are_read_sorted_and_unredeemable_or_empty_ones_are_ignored(mock, bn):
    route = mock.get(host=DEMO, path=EP_EARN_POSITION).respond(json={"total": 4, "rows": [
        _row(total="10.5", product="P1"), _row(total="48.44", product="P2"),
        _row(total="0", product="P3"), _row(total="99", product="P4", can_redeem=False)]})
    rows = bn.earn_flexible()
    assert [(r["productId"], r["amount"]) for r in rows] == [("P2", 48.44), ("P1", 10.5)]
    assert route.calls[0].request.url.params["asset"] == "USDT"
    assert "signature" in route.calls[0].request.url.params       # lecture signée
    assert route.calls[0].request.headers["X-MBX-APIKEY"] == "cle"


def test_redeem_goes_to_spot_only_and_is_partial(mock, bn):
    route = mock.post(host=DEMO, path=EP_EARN_REDEEM).respond(json={"success": True, "redeemId": 1})
    bn.redeem_flexible_to_spot("USDT001", "USDT", 48.44, max_usd=100)
    p = dict(route.calls[0].request.url.params)
    assert p["destAccount"] == "SPOT" and p["redeemAll"] == "false"
    assert p["productId"] == "USDT001" and p["amount"] == "48.44" and "signature" in p
    assert route.call_count == 1


@pytest.mark.parametrize("asset, amount, produit", [
    ("BTC", 1.0, "USDT001"),            # jamais un autre actif qu'une devise de cotation
    ("USDT", 100.01, "USDT001"),        # au-delà du plafond
    ("USDT", 0.0, "USDT001"),
    ("USDT", -5.0, "USDT001"),
    ("USDT", 10.0, "USDT001&destAccount=FUND"),    # injection dans l'identifiant
    ("USDT", 10.0, "../withdraw"),
])
def test_redeem_refuses_before_sending_anything(mock, bn, asset, amount, produit):
    route = mock.post(host=DEMO, path=EP_EARN_REDEEM).respond(json={"success": True})
    with pytest.raises(BrokerError):
        bn.redeem_flexible_to_spot(produit, asset, amount, max_usd=100)
    assert route.call_count == 0


def test_an_uncertain_redeem_is_never_sent_again(mock, bn):
    route = mock.post(host=DEMO, path=EP_EARN_REDEEM).respond(500, json={"msg": "boum"})
    with pytest.raises(OrderUncertain):
        bn.redeem_flexible_to_spot("USDT001", "USDT", 20.0, max_usd=100)
    assert route.call_count == 1               # règle 2 : jamais de renvoi


def test_the_connector_has_no_withdrawal_or_outside_transfer_code():
    """Le robot ne peut ni retirer ni envoyer de l'argent hors de son compte : seuls la lecture
    des portefeuilles et le rachat Earn -> Spot existent."""
    source = inspect.getsource(binance_module).lower()
    for interdit in ("withdraw", "/sapi/v1/capital", "/sapi/v1/asset/transfer", "sub-account",
                     "universal", "/sapi/v1/margin", "/sapi/v1/futures"):
        assert interdit not in source, interdit
    assert binance_module.EARN_DESTINATION == "SPOT"


# --- moteur ------------------------------------------------------------------------------------------

class FakeEarnBroker:
    def __init__(self, spot=0.0, earn=48.44, fail=None):
        self.spot, self.earn, self.fail = spot, earn, fail
        self.calls: list[tuple] = []

    def spot_quote_total(self):
        return self.spot

    def earn_flexible(self):
        return [{"productId": "USDT001", "asset": "USDT", "amount": self.earn}] if self.earn else []

    def redeem_flexible_to_spot(self, product_id, asset, amount, max_usd):
        self.calls.append((product_id, asset, round(amount, 2), max_usd))
        if self.fail:
            raise self.fail


def _engine(tmp_path, broker, *, live=True, actif=True, autonome=True, plafond=100.0):
    clock = {"now": NOW}
    settings = SETTINGS.model_copy(update={
        "mode": "live" if live else "demo",
        "engine": SETTINGS.engine.model_copy(update={
            "rapatrier_earn": actif, "rapatrier_earn_plafond_usd": plafond,
            "owner_validation": not autonome})})
    journal = Journal(tmp_path / "tradebot_live.db", "live", clock=lambda: clock["now"])
    alertes: list[tuple[str, str]] = []
    eng = Engine(settings, journal, alert=lambda n, m: alertes.append((n, m)),
                 clock=lambda: clock["now"])
    eng.brokers["binance"] = broker
    return eng, journal, clock, alertes


def test_all_the_earn_money_is_brought_to_spot_when_spot_is_empty(tmp_path):
    broker = FakeEarnBroker(spot=0.0, earn=48.44)
    eng, _j, _c, alertes = _engine(tmp_path, broker)
    eng._repatriate_earn()
    assert broker.calls == [("USDT001", "USDT", 48.44, 100.0)]
    assert any("remis d'Earn flexible sur le Spot" in m for _n, m in alertes)


def test_spot_is_only_topped_up_to_the_ceiling(tmp_path):
    broker = FakeEarnBroker(spot=80.0, earn=500.0)
    eng, *_ = _engine(tmp_path, broker)
    eng._repatriate_earn()
    assert broker.calls == [("USDT001", "USDT", 20.0, 100.0)]


@pytest.mark.parametrize("spot, earn", [(96.0, 500.0), (0.0, 4.0), (0.0, 0.0)])
def test_nothing_is_moved_when_spot_is_enough_or_earn_is_below_the_minimum(tmp_path, spot, earn):
    broker = FakeEarnBroker(spot=spot, earn=earn)
    eng, *_ = _engine(tmp_path, broker)
    eng._repatriate_earn()
    assert broker.calls == []


@pytest.mark.parametrize("reglage", [{"live": False}, {"actif": False}, {"autonome": False}])
def test_nothing_is_moved_in_demo_when_disabled_or_when_the_owner_must_click(tmp_path, reglage):
    broker = FakeEarnBroker()
    eng, *_ = _engine(tmp_path, broker, **reglage)
    eng._repatriate_earn()
    assert broker.calls == []


def test_nothing_is_moved_when_everything_is_halted(tmp_path):
    broker = FakeEarnBroker()
    eng, *_ = _engine(tmp_path, broker)
    eng.control["halt"] = "test"
    eng._repatriate_earn()
    assert broker.calls == []


def test_nothing_is_moved_while_a_binance_position_is_open(tmp_path):
    broker = FakeEarnBroker()
    eng, journal, *_ = _engine(tmp_path, broker)
    journal.open_position("p1", "binance", "BTCUSDT", "buy", 0.001, 100.0, 95.0, 110.0, "c1")
    eng._repatriate_earn()
    assert broker.calls == []


def test_one_redeem_per_half_hour_even_after_a_restart(tmp_path):
    broker = FakeEarnBroker()
    eng, journal, clock, _a = _engine(tmp_path, broker)
    eng._repatriate_earn()
    eng._repatriate_earn()
    assert len(broker.calls) == 1
    # « redémarrage » : un nouveau moteur sur le même journal ne rachète pas non plus
    eng2 = Engine(eng.settings, journal, alert=lambda *_: None, clock=lambda: clock["now"])
    eng2.brokers["binance"] = broker
    eng2._repatriate_earn()
    assert len(broker.calls) == 1
    clock["now"] += EARN_REDEEM_PAUSE_S + 1
    eng._repatriate_earn()
    assert len(broker.calls) == 2


def test_a_refused_redeem_alerts_in_plain_words_and_is_not_retried_at_once(tmp_path):
    broker = FakeEarnBroker(fail=BrokerError("Binance -2015 : permission manquante"))
    eng, _j, _c, alertes = _engine(tmp_path, broker)
    eng._repatriate_earn()
    eng._repatriate_earn()
    assert len(broker.calls) == 1
    assert any("rapatriement Earn → Spot impossible" in m and "Spot & Margin" in m
               for _n, m in alertes)
    assert not any("secret" in m.lower() for _n, m in alertes)


def test_an_uncertain_redeem_is_not_sent_again_before_the_pause(tmp_path):
    broker = FakeEarnBroker(fail=OrderUncertain("", "HTTP 500"))
    eng, *_ = _engine(tmp_path, broker)
    eng._repatriate_earn()
    eng._repatriate_earn()
    assert len(broker.calls) == 1


def test_the_ceiling_is_bounded_in_the_config():
    from pydantic import ValidationError

    from tradebot.settings import EngineCfg
    base = SETTINGS.engine.model_dump()
    for mauvais in (0, -1, 501):
        with pytest.raises(ValidationError):
            EngineCfg(**{**base, "rapatrier_earn_plafond_usd": mauvais})
    assert SETTINGS.engine.rapatrier_earn is True and SETTINGS.engine.rapatrier_earn_plafond_usd == 100


def test_the_dashboard_explains_that_the_robot_will_bring_the_money_back(tmp_path):
    broker = FakeEarnBroker()
    eng, *_ = _engine(tmp_path, broker)
    eng.wallets["binance"] = {"Spot": 0.0, "Earn": 48.44}
    textes = " ".join(i["action"] for i in eng.pourquoi()["items"])
    assert "remettra lui-même" in textes and "souscription automatique" in textes
