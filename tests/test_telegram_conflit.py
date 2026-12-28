"""18 déc. : « un autre programme utilise le même bot ». Alerte claire, jamais de blocage."""
import asyncio

from telegram.error import Conflict, NetworkError

from tradebot.interfaces import telegram_bot as tg


def _service(clock=None):
    now = clock if clock is not None else {"t": 1000.0}
    alerts = []
    service = tg.TelegramService("1:jeton-de-test", "42", clock=lambda: now["t"])
    service.on_alert = lambda level, message: alerts.append((level, message))
    return service, now, alerts


def _conflicts(service, now, n, step=10.0):
    for _ in range(n):
        service.polling_error(Conflict("terminated by other getUpdates request"))
        now["t"] += step


def test_an_isolated_conflict_stays_silent():
    service, now, alerts = _service()
    _conflicts(service, now, 2)
    assert alerts == []


def test_repeated_conflicts_alert_once_per_hour_at_most():
    service, now, alerts = _service()
    _conflicts(service, now, 30)                          # 5 minutes de conflits
    assert alerts == [("error", tg.CONFLICT_MESSAGE)]
    now["t"] += 3600
    _conflicts(service, now, 3)
    assert len(alerts) == 2                               # le problème persiste : un rappel


def test_conflicts_far_apart_are_not_a_second_program():
    service, now, alerts = _service()
    _conflicts(service, now, 5, step=400.0)               # plus de 5 minutes d'écart
    assert alerts == []


def test_network_errors_are_not_reported_as_conflicts():
    service, now, alerts = _service()
    for _ in range(10):
        service.polling_error(NetworkError("coupure"))
    assert alerts == []


def test_a_broken_alert_never_stops_the_polling():
    service, now, _ = _service()

    def panne(*_):
        raise RuntimeError("journal en panne")

    service.on_alert = panne
    _conflicts(service, now, 3)                           # ne lève rien


def test_the_polling_is_started_with_the_conflict_handler(monkeypatch):
    """Le robot démarre toujours ; la détection est branchée sur la lecture des messages."""
    seen = {}

    class Updater:
        async def start_polling(self, **kwargs):
            seen.update(kwargs)

    class App:
        updater, bot = Updater(), object()

        def add_handler(self, *_):
            pass

        async def initialize(self):
            pass

        async def start(self):
            pass

    class Builder:
        def token(self, _):
            return self

        def build(self):
            return App()

    import telegram.ext

    monkeypatch.setattr(telegram.ext.Application, "builder", staticmethod(Builder))
    service, _, _ = _service()
    asyncio.run(service._start_polling())
    assert seen["error_callback"] == service.polling_error
