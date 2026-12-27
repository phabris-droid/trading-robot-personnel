"""Étape 8 (CDC §7, §8, §10) : rapports, /pret, Telegram, tâches planifiées, tableau de bord."""
import json
import time
from datetime import UTC, datetime

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from tradebot.analysts.news_watch import CalendarEvent, NewsCache, NewsItem
from tradebot.engine import Engine
from tradebot.interfaces import dashboard, reports
from tradebot.interfaces.telegram_bot import Commands, TelegramService, split_message
from tradebot.journal import Journal, _Op
from tradebot.scheduler import Jobs, build_scheduler
from tradebot.settings import load_settings

S = load_settings("config/config.yaml", env={})
T0 = datetime(2026, 11, 10, 12, 0, tzinfo=UTC).timestamp()
OWNER = "424242"


@pytest.fixture
def clock():
    return {"now": T0}


@pytest.fixture
def journal(tmp_path, clock):
    return Journal(tmp_path / "tradebot_demo.db", "demo", clock=lambda: clock["now"])


@pytest.fixture
def engine(journal, clock):
    eng = Engine(S, journal, alert=lambda *_: None, clock=lambda: clock["now"])
    eng.equity = {"binance": 1000.0, "capital": 100.0}
    return eng


def _trade(journal, pid, pnl, ts, market="BTCUSDT"):
    journal._write(_Op("INSERT INTO trades (position_id, platform, market, side, qty, entry, "
                       "exit, pnl, fees, ts) VALUES (?, 'binance', ?, 'buy', 1, 100, 101, ?, 0, ?)",
                       (pid, market, pnl, int(ts)), critical=True))


# --- rapports ------------------------------------------------------------------------------------

def test_pnl_and_life_message(engine, journal):
    _trade(journal, "a", 5.0, T0 - 3600)
    _trade(journal, "b", -2.0, T0 - 2 * 86_400)
    p = reports.pnl_summary(journal, T0)
    assert p == {"jour": 5.0, "sept_jours": 3.0, "trades_7j": 2, "reussite_pct": 50.0}
    msg = reports.life_message(engine)
    assert "DEMO" in msg and "Capital binance : 1000.00" in msg and "P&L jour : +5.00" in msg


def test_last_audit_reads_the_supervisor_report(tmp_path):
    """D3 : un seul auteur d'audit (le superviseur) ; /audit lit le plus récent."""
    audits = tmp_path / "audits"
    assert reports.last_audit(audits) == "Aucun audit pour l'instant."
    audits.mkdir()
    (audits / "audit-2026-11-01.md").write_text("# ancien\n", encoding="utf-8")
    (audits / "audit-2026-11-08.md").write_text("# Audit du superviseur\n", encoding="utf-8")
    assert reports.last_audit(audits).startswith("# Audit du superviseur")
    assert not hasattr(reports, "weekly_audit")


def test_news_and_agenda_messages():
    cache = NewsCache(S.analysts.news_watch, clock=lambda: T0)
    cache.news = {"x": [NewsItem("Exchange hack", T0 - 3600, "x", "crypto", "high"),
                        NewsItem("Calme plat", T0 - 3600, "x", "crypto", "normal")]}
    cache.events = [CalendarEvent("FOMC", "USD", T0 + 7200, "High"),
                    CalendarEvent("PMI", "EUR", T0 + 7200, "Medium")]
    assert "Exchange hack" in reports.news_message(cache, T0)
    assert "Calme plat" not in reports.news_message(cache, T0)
    agenda = reports.agenda_message(cache, T0)
    assert "FOMC" in agenda and "PMI" not in agenda


# --- /pret (CDC §10) -------------------------------------------------------------------------------

def _ready_journal(journal, tmp_path, days=15, gap_s=300):
    start = T0 - days * 86_400
    ops = [_Op("INSERT INTO equity (ts, platform, value) VALUES (?, 'binance', 1000)", (int(t),),
               critical=False) for t in range(int(start), int(T0) + 1, gap_s)]
    journal._write(*ops)
    for i in range(30):
        _trade(journal, f"r{i}", 1.0, T0 - i * 3600)
    validation = tmp_path / "validation.json"
    validation.write_text(json.dumps({m.symbol: "OK" for m in S.markets}), encoding="utf-8")
    return validation


def test_ready_when_every_criterion_is_met(journal, tmp_path):
    validation = _ready_journal(journal, tmp_path)
    criteria = reports.readiness(journal, S, T0, validation)
    assert all(c.ok for c in criteria), reports.readiness_message(criteria)
    assert reports.readiness_message(criteria).endswith("PRÊT pour le réel")


def test_not_ready_on_empty_journal(journal, tmp_path):
    criteria = reports.readiness(journal, S, T0, tmp_path / "absent.json")
    assert not any(c.ok for c in criteria[:2])
    assert "PAS PRÊT" in reports.readiness_message(criteria)


@pytest.mark.parametrize("breakage", ["erreur_ordre", "coupure", "validation", "orphelin"])
def test_each_failed_criterion_blocks_readiness(journal, tmp_path, breakage, clock):
    validation = _ready_journal(journal, tmp_path, gap_s=3600 if breakage == "coupure" else 300)
    if breakage == "erreur_ordre":
        journal.log_event("error", "BTCUSDT : ordre incertain non résolu")
    if breakage == "validation":
        validation.write_text(json.dumps({"BTCUSDT": "A_REVOIR"}), encoding="utf-8")
    if breakage == "orphelin":
        journal.save_order("perdu", "binance", "BTCUSDT", "buy", 1, "filled")
    assert "PAS PRÊT" in reports.readiness_message(reports.readiness(journal, S, T0, validation))


# --- Telegram ---------------------------------------------------------------------------------------

def test_split_message_respects_telegram_limit():
    parts = split_message("ligne\n" * 2000)
    assert len(parts) > 1 and all(0 < len(p) <= 4096 for p in parts)
    assert split_message("") == ["(vide)"]


def test_commands_only_from_owner(engine, clock):
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    assert cmd.handle("999", "/urgence") == []
    assert cmd.handle(OWNER, "/statut")[0].startswith("Mode DEMO")


@pytest.mark.parametrize("command,expected", [
    ("/positions", "Aucune position"), ("/trades", "Aucun trade"), ("/pnl", "P&L jour"),
    ("/vie", "Capital total"), ("/rapport", "Rapport du matin"), ("/news", "Veille"),
    ("/agenda", "Agenda"), ("/audit", "Aucun audit"), ("/pret", "PAS PRÊT"), ("/aide", "/urgence"),
])
def test_every_command_answers(engine, clock, tmp_path, command, expected):
    cmd = Commands(engine, OWNER, audits_dir=str(tmp_path), clock=lambda: clock["now"])
    assert expected in "\n".join(cmd.handle(OWNER, command))


def test_pause_and_resume_commands(engine, clock):
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    cmd.handle(OWNER, "/pause")
    assert engine.status() == "en pause"
    cmd.handle(OWNER, "/reprendre")
    assert engine.status() == "actif"


def test_emergency_requires_typing_arret_within_60_seconds(engine, clock):
    """D2 : même confirmation que le tableau de bord : /urgence puis taper ARRÊT (60 s).
    /confirmer ne déclenche JAMAIS l'arrêt d'urgence."""
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    assert "Aucun arrêt" in cmd.handle(OWNER, "ARRÊT")[0]              # rien demandé
    assert "ARRÊT" in cmd.handle(OWNER, "/urgence")[0]
    cmd.handle(OWNER, "/confirmer")                                     # ne suffit pas
    assert engine.control["emergency"] is False
    cmd.handle(OWNER, "/urgence")
    clock["now"] += 61
    assert "délai" in cmd.handle(OWNER, "ARRÊT")[0]
    assert engine.control["emergency"] is False
    cmd.handle(OWNER, "/urgence")
    clock["now"] += 30
    assert "ARRÊT D'URGENCE" in cmd.handle(OWNER, "arret")[0]
    assert engine.control["emergency"] is True


def test_ouvrir_asks_confirmation_then_queues_a_forced_open(engine, clock):
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    assert "Usage" in cmd.handle(OWNER, "/ouvrir")[0]
    assert "/confirmer" in cmd.handle(OWNER, "/ouvrir eurusd vente")[0]
    assert engine._requests == []                                       # rien sans confirmation
    assert "prochain cycle" in cmd.handle(OWNER, "/confirmer")[0]
    assert engine._requests == [{"type": "ouvrir", "symbol": "EURUSD", "side": "sell"}]
    cmd.handle(OWNER, "/ouvrir BTCUSDT")
    clock["now"] += 61
    assert "Rien à confirmer" in cmd.handle(OWNER, "/confirmer")[0]


def test_statut_shows_pause_causes_with_their_origin(engine, clock):
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    engine.pause_entries("commande /pause")
    engine._add_cause("plancher", "binance", "*", "baisse de 21 %")
    text = "\n".join(cmd.handle(OWNER, "/statut"))
    assert "manuelle" in text and "plancher" in text and "▶ Reprendre nécessaire" in text
    assert "Positions ouvertes : 0" in text


def test_valider_unknown_suggestion_lists_the_waiting_ones(engine, clock):
    cmd = Commands(engine, OWNER, clock=lambda: clock["now"])
    assert "aucune" in cmd.handle(OWNER, "/valider S9")[0]


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **_options):
        self.sent.append((chat_id, text))


def test_telegram_service_sends_split_notifications_to_owner_only():
    bot = FakeBot()
    svc = TelegramService("jeton-secret", OWNER, bot=bot)
    svc.start()
    svc.send("x" * 5000)
    for _ in range(50):
        if len(bot.sent) == 2:
            break
        time.sleep(0.02)
    assert [c for c, _ in bot.sent] == [OWNER, OWNER]
    assert sum(len(t) for _, t in bot.sent) == 5000
    assert "jeton-secret" not in repr(svc)


def test_telegram_disabled_without_token_never_fails():
    svc = TelegramService("", "")
    svc.start()
    svc.send("rien")
    assert svc.enabled is False


# --- tâches planifiées -----------------------------------------------------------------------------

def test_watchdog_alerts_once_when_engine_is_silent_then_recovers(engine, clock):
    sent = []
    jobs = Jobs(engine, sent.append)
    engine.last_cycle_ts = T0
    jobs.watchdog()
    clock["now"] += 6 * 60
    jobs.watchdog()
    jobs.watchdog()
    assert len(sent) == 1 and "muet" in sent[0]
    engine.last_cycle_ts = clock["now"]
    jobs.watchdog()
    assert "de nouveau actif" in sent[-1]


def test_no_trade_alert_after_n_days_with_reasons_then_once_a_day(engine, journal, clock):
    sent = []
    jobs = Jobs(engine, sent.append)
    journal.save_equity("binance", 48.0)                 # début d'activité du journal
    days = S.engine.alerte_sans_trade_jours
    clock["now"] += (days * 86400) - 3600                # juste avant le seuil
    jobs.no_trade_alert()
    assert sent == []
    clock["now"] += 2 * 3600                             # seuil dépassé
    jobs.no_trade_alert()
    jobs.no_trade_alert()                                # même jour : pas de répétition
    assert len(sent) == 1 and "Aucun trade depuis" in sent[0]
    clock["now"] += 86400 + 60                           # le lendemain : rappel
    jobs.no_trade_alert()
    assert len(sent) == 2


def test_no_trade_alert_silent_when_a_trade_happened_recently(engine, journal, clock):
    sent = []
    jobs = Jobs(engine, sent.append)
    journal.save_equity("binance", 48.0)
    clock["now"] += 5 * 86400
    journal.open_position("p1", "binance", "BTCUSDT", "buy", 0.001, 100.0, 95.0, 110.0, "c1")
    clock["now"] += 3600
    jobs.no_trade_alert()
    assert sent == []


def test_no_trade_alert_silent_on_an_empty_journal(engine):
    sent = []
    Jobs(engine, sent.append).no_trade_alert()
    assert sent == []


def test_no_trade_threshold_is_bounded_in_the_config():
    import pytest as _pytest
    from pydantic import ValidationError

    from tradebot.settings import EngineCfg
    base = S.engine.model_dump()
    for bad in (0, 31):
        with _pytest.raises(ValidationError):
            EngineCfg(**{**base, "alerte_sans_trade_jours": bad})


def test_major_announcement_notified_once_one_hour_before(engine):
    sent = []
    cache = NewsCache(S.analysts.news_watch, clock=lambda: T0)
    cache.events = [CalendarEvent("NFP", "USD", T0 + 50 * 60, "High"),
                    CalendarEvent("Trop tard", "USD", T0 + 3 * 3600, "High")]
    jobs = Jobs(engine, sent.append, news=cache)
    jobs.announcements()
    jobs.announcements()
    assert len(sent) == 1 and "NFP" in sent[0] and "50 min" in sent[0]


def test_healthcheck_pinged_only_when_engine_alive(engine, clock):
    with respx.mock() as m:
        route = m.get("https://hc-ping.example/abc").respond(200)
        jobs = Jobs(engine, lambda _m: None, healthchecks_url="https://hc-ping.example/abc",
                    http=httpx.Client())
        engine.last_cycle_ts = T0
        jobs.healthcheck()
        clock["now"] += 10 * 60
        jobs.healthcheck()
    assert route.call_count == 1


def test_morning_report_is_sent(engine):
    sent = []
    jobs = Jobs(engine, sent.append)
    jobs.morning()
    assert sent and sent[0].startswith("☀️ Rapport du matin")


def test_scheduler_uses_config_times_in_utc(engine):
    sched = build_scheduler(Jobs(engine, lambda _m: None), S)
    jobs = {j.id: str(j.trigger) for j in sched.get_jobs()}
    assert set(jobs) == {"rapport_matin", "audit_hebdomadaire", "chien_de_garde", "annonces",
                         "informations", "healthchecks", "sans_trade"}
    assert "hour='7'" in jobs["rapport_matin"] and "day_of_week='sun'" in jobs["audit_hebdomadaire"]
    assert "hour='18'" in jobs["audit_hebdomadaire"]


# --- tableau de bord : état et actions -------------------------------------------------------------

GOOD = ("admin", "mot-de-passe-solide")


@pytest.fixture
def client(engine):
    dashboard.configure(*GOOD)
    dashboard.configure_engine(engine)
    yield TestClient(dashboard.app)
    dashboard.configure("", "")
    dashboard.configure_engine(None)


def test_state_requires_auth_and_shows_everything(client, journal, engine):
    _trade(journal, "a", 2.0, T0 - 60)
    journal.log_event("info", "BTCUSDT : position ouverte")
    assert client.get("/api/state").status_code == 401
    s = client.get("/api/state", auth=GOOD).json()
    assert s["mode"] == "demo" and s["statut"] == "actif" and s["capital_total"] == 1100.0
    assert s["trades"][0]["pnl"] == 2.0 and s["evenements"][0]["message"].startswith("BTCUSDT")


def test_platform_without_confirmed_capital_stays_visible(client, engine):
    """14 déc. : compte réel vide -> la carte Binance disparaissait du tableau de bord."""
    engine.brokers["binance"] = object()
    engine.equity.pop("binance", None)
    engine.unconfirmed_equity["binance"] = 0.0
    s = client.get("/api/state", auth=GOOD).json()
    assert s["capital_non_confirme"]["binance"] == 0.0 and "binance" not in s["capital"]
    page = client.get("/", auth=GOOD).text
    assert "ROBOT EN PAUSE" in page and "ROBOT ACTIF" in page


def test_binance_wallets_are_shown_but_never_counted_as_capital(client, engine):
    engine.wallets["binance"] = {"USDⓈ-M Futures": 30.5, "Earn": 17.95}
    s = client.get("/api/state", auth=GOOD).json()
    assert s["portefeuilles"]["binance"]["Earn"] == 17.95 and s["capital_total"] == 1100.0
    assert "Portefeuille " in client.get("/", auth=GOOD).text


def test_dashboard_explains_why_the_robot_does_not_trade_money_not_on_spot(client, engine):
    """26 déc. : 48,44 $ chez Binance mais 0 $ en USDT sur le Spot -> le robot refusait tout sans
    que le tableau de bord ne le dise."""
    engine.brokers["binance"] = object()
    engine.equity.pop("binance", None)
    engine.wallets["binance"] = {"Spot": 0.0, "Earn": 48.44}
    s = client.get("/api/state", auth=GOOD).json()
    p = s["pourquoi"]
    assert p["peut_trader"] is False
    argent = [i for i in p["items"] if "pas disponible" in i["titre"]]
    assert argent and argent[0]["niveau"] == "bloquant"
    assert "48.44" in argent[0]["detail"] and "0.00 $ en USDT sur le Spot" in argent[0]["detail"]
    assert "Spot" in argent[0]["action"]
    page = client.get("/", auth=GOOD).text
    assert "Pourquoi le robot ne trade pas" in page and "Le robot gagne-t-il de l'argent" in page


def test_dashboard_shows_the_measured_profitability_without_promising_a_gain(client, engine):
    s = client.get("/api/state", auth=GOOD).json()
    texte = " ".join(s["bilan_regles"]["lignes"])
    assert s["bilan_regles"]["date"] == "22/12/2026"
    assert "perdu" in texte and "0,71" in texte and "ne changent ni ses règles ni son gain" in texte
    assert s["pourquoi"]["trades_fermes"] == 0 and s["pourquoi"]["gain_net"] == 0.0


def test_dashboard_groups_the_recent_refusals_and_counts_signals(client, engine, journal, clock):
    journal.save_decision("BTCUSDT", 1, "moteur", True, "capital non confirmé récemment (il y a 1 s)")
    journal.save_decision("BTCUSDT", 2, "moteur", True, "capital non confirmé récemment (il y a 9 s)")
    journal.save_decision("ETHUSDT", 3, "pause", True, "plancher : baisse de 100 %")
    p = client.get("/api/state", auth=GOOD).json()["pourquoi"]
    groupes = {i["detail"]: i["titre"] for i in p["items"] if i["titre"].startswith("Refusé")}
    assert groupes["capital non confirmé récemment"] == "Refusé 2 fois en 24 h"
    assert groupes["plancher : baisse de 100 %"] == "Refusé 1 fois en 24 h"


def test_ticker_lists_markets_with_biggest_rise_first(client, engine):
    import pandas as pd

    engine._update_ticker("BTCUSDT", pd.DataFrame({"close": [100.0] * 24 + [99.0]}))
    engine._update_ticker("GOLD", pd.DataFrame({"close": [100.0] * 24 + [102.0]}))
    engine._update_ticker("ETHUSDT", pd.DataFrame({"close": [100.0] * 5}))   # trop court
    cours = client.get("/api/state", auth=GOOD).json()["cours"]
    assert [c["symbole"] for c in cours] == ["GOLD", "BTCUSDT"]
    assert round(cours[0]["change_pct"], 6) == 2.0 and cours[1]["price"] == 99.0

    class Quotes:                                  # prix du moment, à chaque cycle
        def quote(self, _symbol):
            return 109.0, 111.0

    engine.brokers["binance"] = Quotes()
    engine._refresh_ticker()
    assert engine.ticker["BTCUSDT"]["price"] == 110.0
    assert round(engine.ticker["BTCUSDT"]["change_pct"], 6) == 10.0


def test_candles_are_sent_to_the_dashboard(client, engine):
    import pandas as pd

    df = pd.DataFrame({k: [float(i) for i in range(1, 101)]
                       for k in ("close_ts", "open", "high", "low", "close")})
    engine._update_ticker("BTCUSDT", df)
    bougies = client.get("/api/state", auth=GOOD).json()["bougies"]["BTCUSDT"]
    assert len(bougies) == 72 and bougies[-1] == [100.0] * 5


def test_one_second_candles_for_crypto_only(client, engine):
    rows = [[t * 1000, str(t), str(t + 2), str(t - 1), str(t + 1), "1"] for t in range(10, 20)]
    assert dashboard.second_candles(rows)[0] == [11, 10.0, 12.0, 9.0, 11.0]
    dashboard._short_cache.clear()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r".*/api/v3/klines.*").mock(return_value=httpx.Response(200, json=rows))
        r = client.get("/api/bougies?marche=BTCUSDT", auth=GOOD)
    assert r.status_code == 200 and len(r.json()["bougies"]) == 10
    assert client.get("/api/bougies?marche=GOLD", auth=GOOD).status_code == 404
    assert client.get("/api/bougies?marche=BTCUSDT").status_code == 401


def test_autonomy_needs_auth_and_confirmation(client, engine):
    assert client.post("/api/autonome", json={"actif": True}).status_code == 401
    assert client.post("/api/autonome", auth=GOOD, json={"actif": True}).status_code == 400
    r = client.post("/api/autonome", auth=GOOD, json={"actif": False, "confirmer": True})
    assert r.status_code == 200 and "MANUEL" in r.json()["message"]
    assert client.get("/api/state", auth=GOOD).json()["autonome"] is False


def test_pause_resume_and_emergency_with_confirmation(client, engine):
    assert client.post("/api/pause", auth=GOOD).json()["statut"] == "en pause"
    assert client.post("/api/reprendre", auth=GOOD).json()["statut"] == "actif"
    assert client.post("/api/urgence", auth=GOOD, json={}).status_code == 400
    assert engine.control["emergency"] is False
    r = client.post("/api/urgence", auth=GOOD, json={"confirmer": True})
    assert r.json()["statut"] == "arrêt d'urgence"


def test_actions_refused_from_another_origin(client, engine):
    r = client.post("/api/urgence", auth=GOOD, json={"confirmer": True},
                    headers={"Origin": "https://pirate.example"})
    assert r.status_code == 403 and engine.control["emergency"] is False


def test_page_has_no_external_resource(client):
    html = client.get("/", auth=GOOD).text
    assert "http://" not in html.replace("http://127", "") and "https://" not in html
    assert "setTimeout(boucle, delaiMs)" in html and "ARRÊT D'URGENCE" in html
    assert "setInterval(charger, 10000)" not in html             # K6 : plus de délai codé en dur


def test_refresh_delay_comes_from_config(client, engine):
    """K6 : la page se rafraîchit selon dashboard.refresh_seconds (config.yaml)."""
    s = client.get("/api/state", auth=GOOD).json()
    assert s["rafraichissement_s"] == engine.settings.dashboard.refresh_seconds
    assert "s.rafraichissement_s" in client.get("/", auth=GOOD).text



def test_missing_validation_explains_how_to_run_it_in_the_container(journal, tmp_path):
    [crit] = [c for c in reports.readiness(journal, S, T0, tmp_path / "absent.json")
              if c.name.startswith("Validation")]
    assert not crit.ok and "docker compose exec tradebot" in crit.value


# --- K7 : journalisation JSON (structlog) ----------------------------------------------------------

def test_logs_are_one_json_line_per_event(capsys):
    from tradebot.logs import log

    log("warning", "BTCUSDT : stop reposé", marche="BTCUSDT")
    log("niveau-inconnu", "message quand même écrit")
    lines = capsys.readouterr().err.strip().splitlines()
    first, second = (json.loads(x) for x in lines[-2:])
    assert first["event"] == "BTCUSDT : stop reposé" and first["level"] == "warning"
    assert first["marche"] == "BTCUSDT" and "T" in first["timestamp"]
    assert second["level"] == "error"


def test_engine_default_alert_is_the_single_json_logger(capsys):
    """D5 : une seule fonction d'alerte par défaut (moteur et démarrage), en JSON."""
    import tradebot.__main__ as entry
    from tradebot import engine as engine_module
    from tradebot.logs import log

    eng = Engine(S, None, connectors={})
    assert eng._alert_out is log
    assert not hasattr(engine_module, "_stderr_alert") and not hasattr(entry, "_alert")
    eng._alert_out("critical", "journal indisponible")
    data = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert data == {"event": "journal indisponible", "level": "critical",
                    "timestamp": data["timestamp"]}


def test_command_from_another_user_in_the_owner_chat_is_ignored(engine):
    """Sécurité n° 12 : le chat ET l'auteur doivent être le propriétaire."""
    cmd = Commands(engine, OWNER)
    assert cmd.handle(OWNER, "/urgence", user_id="777777") == []
    assert engine.control["emergency"] is False
    assert cmd.handle(OWNER, "/statut", user_id=OWNER)[0].startswith("Mode DEMO")


# --- vérification des connexions (jour 1 de la démo) ---------------------------------------------

def test_connection_check_is_read_only_and_never_prints_secrets():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "check_connections", Path(__file__).parents[1] / "scripts" / "check_connections.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env = {"TELEGRAM_BOT_TOKEN": "1:jeton-de-test", "TELEGRAM_OWNER_CHAT_ID": "42"}
    with respx.mock() as m:
        m.get("https://api.telegram.org/bot1:jeton-de-test/getMe").respond(
            json={"ok": True, "result": {"username": "tradebot_test_bot"}})
        sent = m.post("https://api.telegram.org/bot1:jeton-de-test/sendMessage").respond(
            json={"ok": True})
        results = mod.run(S, env, httpx.Client())
    by = {name: (status, detail) for status, name, detail in results}
    assert by["Telegram"][0] == mod.OK and sent.call_count == 1
    assert by["Binance"][0] == mod.SKIP and by["Capital.com"][0] == mod.SKIP
    assert by["Claude (IA)"][0] == mod.SKIP
    assert all("jeton-de-test" not in d for _, _, d in results)
    with respx.mock() as m:
        m.get("https://api.telegram.org/bot1:jeton-de-test/getMe").respond(401)
        results = mod.run(S, env, httpx.Client())
    status, _, detail = next(r for r in results if r[1] == "Telegram")
    assert status == mod.KO and "HTTP 401" in detail and "jeton-de-test" not in detail


def test_connection_check_accepts_a_convertible_account_currency(monkeypatch):
    """Audit sécurité n° 12 du 18 nov. : comme le moteur (P2), un compte Capital.com en EUR
    est accepté avec son cours ; sans cours, KO avec un message lisible (sans secret)."""
    import importlib.util
    from pathlib import Path

    from tradebot.brokers import capital

    spec = importlib.util.spec_from_file_location(
        "check_connections", Path(__file__).parents[1] / "scripts" / "check_connections.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class FakeCap:
        account_currency = "EUR"
        rate = 1.08

        def login(self):
            return None

        def equity(self):
            return 1000.0

        def usd_rate(self, cur):
            return self.rate

        def min_qty(self, s):
            return 0.01

        def quote(self, s):
            return 1.0, 1.1

        def candles(self, s, n):
            return [0] * n

    fake = FakeCap()
    monkeypatch.setattr(capital.CapitalCFD, "from_settings", lambda *a, **k: fake)
    env = {"CAPITAL_API_KEY": "k", "CAPITAL_IDENTIFIER": "i", "CAPITAL_PASSWORD": "p"}
    by = {n: (s, d) for s, n, d in mod.run(S, env, httpx.Client())}
    status, detail = by["Capital.com : solde et devise"]
    assert status == mod.OK and "1080.00 USD" in detail
    fake.rate = float("nan")
    by = {n: (s, d) for s, n, d in mod.run(S, env, httpx.Client())}
    status, detail = by["Capital.com : solde et devise"]
    assert status == mod.KO and "sans cours de conversion" in detail


def test_external_titles_are_neutralised_in_every_telegram_message():
    """Audit sécurité du 30 nov. : /news, /agenda et le résumé de l'IA reprenaient les titres
    bruts (lien ou /commande cliquable dans Telegram)."""
    cache = NewsCache(S.analysts.news_watch, clock=lambda: T0)
    cache.news = {"x": [NewsItem("Hack, voir https://pirate.example /reprendre", T0 - 3600, "x",
                                 "crypto", "high")]}
    cache.events = [CalendarEvent("FOMC /urgence http://x.example", "USD", T0 + 7200, "High")]
    for text in (reports.news_message(cache, T0), reports.agenda_message(cache, T0)):
        assert "https://" not in text and "http://" not in text
        assert " /reprendre" not in text and " /urgence" not in text



def test_dashboard_exposes_the_rules_and_requires_confirmation(client, engine):
    """D2 : causes avec origine, suggestions, analyses ; ouverture forcée et validation exigent
    l'authentification ET une confirmation explicite."""
    engine._add_cause("plancher", "binance", "*", "baisse de 21 %")
    s = client.get("/api/state", auth=GOOD).json()
    assert s["causes"][0]["origin"] == "plancher" and s["causes"][0]["auto"] is False
    assert s["suggestions"] == [] and s["analyses"] == []
    assert {m["symbole"] for m in s["marches"]} >= {"BTCUSDT", "GOLD"}
    for path in ("/api/ouvrir", "/api/suggestion"):
        assert client.post(path, json={"confirmer": True}).status_code == 401
        assert client.post(path, auth=GOOD, json={}).status_code == 400
    assert engine._requests == []
    r = client.post("/api/ouvrir", auth=GOOD,
                    json={"marche": "EURUSD", "sens": "sell", "confirmer": True})
    assert "prochain cycle" in r.json()["message"]
    assert engine._requests == [{"type": "ouvrir", "symbol": "EURUSD", "side": "sell"}]
    r = client.post("/api/suggestion", auth=GOOD, json={"id": "S9", "confirmer": True})
    assert "introuvable" in r.json()["message"]


def test_all_news_and_events_are_forwarded_once_to_telegram(engine):
    sent = []
    cache = NewsCache(S.analysts.news_watch, clock=lambda: T0)
    url = "https://www.decrypt.co/feed"
    item = NewsItem("Voir https://piege.example /reprendre", T0 - 60, url, "crypto", "high")
    old = NewsItem("Vieille nouvelle", T0 - 2 * 86_400, url, "crypto")
    cache.news = {url: [item, old]}
    cache.geo = {"https://feeds.bbci.co.uk/news/world/rss.xml": [
        NewsItem("Sommet à Genève", T0 - 120, "https://feeds.bbci.co.uk/news/world/rss.xml",
                 "macro")]}
    cache.events = [CalendarEvent("CPI", "EUR", T0 + 3600, "Low")]
    jobs = Jobs(engine, sent.append, news=cache)
    jobs.news_digest()
    jobs.news_digest()
    assert len(sent) == 1
    text = sent[0]
    assert "Sommet à Genève" in text and "CPI" in text and "⚠️" in text
    assert "Vieille nouvelle" not in text
    assert "https://" not in text and " /reprendre" not in text
    assert "— DECRYPT —" in text and "— BBCI —" in text
