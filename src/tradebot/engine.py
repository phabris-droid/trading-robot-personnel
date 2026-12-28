"""Moteur principal (CDC §3, §6 « Robustesse du moteur »).

Cycle :
  0. rejeu du journal si des écritures sont en attente ;
  1. reconnexion des plateformes absentes (toutes les 5 min) ;
  2. capital de chaque plateforme ;
  3. ordres incertains : recherchés par identifiant client, marché bloqué, pause après 30 min ;
  4. positions ouvertes : stop chez la plateforme vérifié/reposé, stop logiciel sur bid/ask,
     sorties anticipées des stratégies ;
  5. marchés : une décision par bougie clôturée (try/except isolé par marché) ;
  6. réconciliation tous les N cycles (la plateforme fait foi) ;
  7. battement de cœur du chien de garde.

Règles :
- une erreur sur un marché ou une plateforme n'empêche jamais la gestion des autres ;
- au redémarrage, la dernière bougie vue n'est jamais tradée ; au tout premier démarrage,
  la première bougie observée est seulement mémorisée ;
- arrêt propre sur SIGTERM : le cycle en cours se termine, les stops restent posés ;
- journal indisponible : alerte, les positions restent gérées (écritures rejouées plus tard).
Règles automatiques (décision D2, 30 nov.) : elles n'utilisent QUE la pause des entrées,
avec une origine par cause (voir risk/rules.py) ; aucune règle ne ferme une position ni ne
déclenche l'arrêt d'urgence.
"""
from __future__ import annotations

import json
import math
import signal
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from tradebot.brokers.base import PositionInconsistent
from tradebot.analysts import event_report
from tradebot import performance
from tradebot.analysts.base import AdvisorContext, run_chain
from tradebot.analysts.geopolitics import safe_title
from tradebot.analysts.news_watch import ALERT_AFTER_FAILURES
from tradebot.execution.orders import open_trade, record_position, resolve_uncertain
from tradebot.execution.reconciliation import reconcile
from tradebot.journal import EVENT_LEVELS, Journal, JournalUnavailable
from tradebot.logs import log
from tradebot.risk import rules, socle
from tradebot.risk.breakers import FOREX_PLATFORMS, Breakers, utc_day, utc_midnight
from tradebot.performance import SUSPENSIONS_KEY
from tradebot.risk.sizing import position_size
from tradebot.strategies.base import Signal
from tradebot.strategies.indicators import atr
from tradebot.settings import CANDLES_FETCHED, Settings
from tradebot.strategies import EXITS, REGISTRY
from tradebot.validation import VALIDATION_PATH, load_verdicts

ADVISOR_LABELS = {"veille": "Veille des actualités", "géopolitique": "Veille géopolitique",
                  "financier": "Analyste financier", "risques": "Analyste des risques",
                  "ia": "Intelligence artificielle"}
FIGURE_LABELS = {"gain_risque": "gain/risque", "centile_volatilite": "volatilité (centile)",
                 "tendance_de_fond": "tendance de fond", "bougie_en_atr": "taille de bougie (ATR)",
                 "risque_ouvert_pct": "risque ouvert %", "chute_24h_pct": "chute sur 24 h %"}
CANDLES = CANDLES_FETCHED            # ADV3 : même valeur que la validation de config.yaml
CANDLE_S = 3600                    # bougies 1 h (CDC §3)
ACCOUNT_CURRENCY = "USD"           # A10 : devise des calculs de capital et de risque
EARN_MIN_USD = 5.0                 # rapatriement Earn : minimum d'un ordre Binance (NOTIONAL 5 $)
EARN_REDEEM_PAUSE_S = 1800         # un seul rachat Earn par 30 min, même après un redémarrage

Alert = Callable[[str, str], None]


class Engine:
    def __init__(self, settings: Settings, journal: Journal | None = None,
                 connectors: dict[str, Callable[[], Any]] | None = None,
                 alert: Alert | None = None, clock: Callable[[], float] = time.time,
                 analysts: list | None = None, news=None):
        self.settings = settings
        self.journal = journal
        self.analysts = list(analysts or [])     # équipe d'analyse (CDC §5), dans l'ordre
        self.news = news                         # veille : flux RSS + calendrier (NewsCache)
        self.connectors = connectors or {}       # plateforme -> fonction de connexion
        self.brokers: dict[str, Any] = {}        # interface Broker (duck typing)
        self._alert_out = alert or log   # D5 : alerte par défaut unique (JSON)
        self._clock = clock
        self._stop = False
        self.cycles = 0
        self.last_cycle_ts: float | None = None  # battement de cœur (chien de garde)
        self.blocked: set[str] = set()           # marchés bloqués ce cycle (ordre incertain)
        self.equity: dict[str, float] = {}
        self.unconfirmed_equity: dict[str, float] = {}   # affichage seul (compte vide, K1)
        self.wallets: dict[str, dict[str, float]] = {}   # affichage seul (tous portefeuilles)
        self._wallets_ts: dict[str, float] = {}
        self.ticker: dict[str, dict] = {}                # affichage seul (bandeau défilant)
        self.chart: dict[str, list] = {}                 # affichage seul (graphique en bougies)
        self.breakers = Breakers(settings.risk, journal, clock)   # disjoncteurs (CDC §4)
        # A4 : verrou de l'état de contrôle, modifié aussi par Telegram et le tableau de bord
        self._lock = threading.RLock()
        self.control = self._load_control()   # arrêt d'urgence, pause globale (persistants)
        # K8 : marché -> raison, pause jusqu'à /reprendre, conservée au redémarrage
        self.paused: dict[str, str] = self.control["markets"]
        self._last_connect: dict[str, float] = {}
        self._equity_saved: dict[str, float] = {}   # A7 : dernier point de capital journalisé
        self._next_candle: dict[str, int] = {}   # A8 : pas de relecture avant la bougie suivante
        self._pending_checked = False             # T3 : ordres « pending » d'avant l'arrêt
        self._equity_ts: dict[str, float] = {}   # T8 : heure de la dernière lecture confirmée
        # 23 déc. : POURQUOI la dernière lecture n'a pas été retenue (affiché dans le refus T8) ;
        # diagnostic seulement, aucune décision n'en dépend
        self._equity_why: dict[str, str] = {}
        self._had_position: dict[str, bool] = {}   # à la lecture précédente
        self.validation_path = VALIDATION_PATH     # verdicts de la validation historique
        self.pipeline_path = performance.PIPELINE_PATH   # validation V3
        self._seen: dict[str, int] = {}          # dernière bougie vue (copie mémoire)
        self._last_alerts: dict[str, str] = {}
        self._rule_checked: dict[str, int] = {}   # D2 : dernière bougie testée par cause
        self._legacy_checked = False              # D2 : ancien arrêt de sécurité converti
        self._rule_alert_ts: dict[str, float] = {}   # D2 : anti-répétition
        # D2 : rédaction des analyses par Claude (None = calculs seuls)
        self.writer: Callable[[str], str | None] | None = None
        self._analyses: list[dict] = self._load_analyses()
        # D2 : demandes du propriétaire (suggestion validée, ouverture forcée), exécutées par
        # le moteur lui-même au cycle suivant (jamais en parallèle d'un cycle)
        self._requests: list[dict] = []
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, self._on_sigterm)

    # --- utilitaires ------------------------------------------------------------------------

    def _on_sigterm(self, *_):
        self._stop = True

    def alert(self, level: str, message: str, key: str | None = None) -> None:
        """Alerte (Telegram à l'étape 8) ; un même message répété n'est envoyé qu'une fois."""
        if key is not None and self._last_alerts.get(key) == message:
            return
        if key is not None:
            self._last_alerts[key] = message
        self._alert_out(level, message)
        self._j("log_event", level if level in EVENT_LEVELS else "info", message)

    def _j(self, method: str, *args, **kwargs):
        """Appel journal : une panne ne bloque jamais le moteur."""
        if self.journal is None:
            return None
        try:
            return getattr(self.journal, method)(*args, **kwargs)
        except JournalUnavailable:
            if method != "log_event":
                # R11 : une seule alerte par panne (message stable, dédupliqué), pas une par
                # écriture : sinon Telegram limite le débit et les vraies alertes se perdent
                self.alert("critical", "journal indisponible : positions gérées en mémoire",
                           key="journal")
            return None

    def _pause(self, market: str, reason: str) -> None:
        with self._lock:
            if self.paused.get(market) == reason:
                return
            self.paused[market] = reason
            self._save_control()
        self.alert("critical", f"{market} en pause : {reason}")

    # --- boucle -----------------------------------------------------------------------------

    def run(self) -> None:
        last_error = None
        while not self._stop:
            started = time.monotonic()
            # une erreur de cycle ne doit jamais arrêter le robot
            try:
                self.cycle()
                last_error = None
            except Exception as exc:  # noqa: BLE001
                msg = f"{type(exc).__name__}: {exc}"
                if msg != last_error:  # pas de répétition du même message à chaque cycle
                    log("error", f"Erreur pendant le cycle : {msg}")
                last_error = msg
            self._sleep(self.settings.cycle_seconds - (time.monotonic() - started))

    def _sleep(self, seconds: float) -> None:
        """Attente découpée pour réagir à SIGTERM en moins d'une seconde."""
        end = time.monotonic() + max(0.0, seconds)
        while not self._stop and time.monotonic() < end:
            time.sleep(min(1.0, end - time.monotonic()))

    def cycle(self) -> None:
        now = int(self._clock())
        self.cycles += 1
        if self.journal is not None and self.journal.pending:
            if not self.journal.flush():
                self.alert("critical", "journal indisponible : positions gérées en mémoire",
                           key="journal")
        if self.journal is not None and not self.journal.pending:
            self._last_alerts.pop("journal", None)   # R11 : la prochaine panne sera signalée
        if not self._control_loaded:
            self._step("contrôle", self._reload_control)
        # ADV15 : chaque étape est isolée ; une erreur (état illisible…) n'empêche jamais
        # l'arrêt d'urgence ni le battement de cœur
        self._step("connexion", lambda: self._connect(now))
        self._step("capital", self._read_equity)
        self._step("rapatriement Earn", self._repatriate_earn)
        self._step("verrous du réel", self._announce_locks)
        self._step("ordres incertains", lambda: self._resolve_uncertain(now))
        self._step("positions", self._manage_positions)
        self._step("règles", lambda: self._apply_rules(now))
        self._step("demandes du propriétaire", self._process_requests)
        self._step("arrêt d'urgence", self._emergency_close)
        self._step("veille", self._refresh_news)
        banned = {name for name in self.brokers if self._banned(name, now)}
        for market in self.settings.markets:
            if not market.enabled or market.platform not in self.brokers:
                continue
            if market.platform in banned:            # HTTP 418 : aucune nouvelle entrée
                continue
            try:                                   # une erreur sur un marché est isolée
                self._decide(market)
            except Exception as exc:  # noqa: BLE001
                self.alert("error", f"{market.symbol} : {type(exc).__name__}: {exc}",
                           key=f"market:{market.symbol}")
        self._step("cours", self._refresh_ticker)
        if self.cycles % self.settings.engine.reconcile_every_cycles == 0:
            self._step("réconciliation", self._reconcile)
        self.last_cycle_ts = now                   # battement de cœur

    def _step(self, name: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            self.alert("error", f"étape {name} : {type(exc).__name__}: {exc}", key=f"step:{name}")

    def _banned(self, name: str, now: int) -> bool:
        until = getattr(self.brokers.get(name), "banned_until", 0) or 0
        if until > now:
            self.alert("critical", f"{name} : IP bannie (HTTP 418) jusqu'à {until:.0f}, "
                                   "aucune nouvelle entrée", key=f"ban:{name}")
            return True
        return False

    # --- étapes du cycle --------------------------------------------------------------------

    def _connect(self, now: int) -> None:
        """Plateforme en panne au démarrage : n'arrête pas l'autre, nouvel essai toutes les
        N minutes."""
        retry = self.settings.engine.platform_reconnect_minutes * 60
        for name, connect in self.connectors.items():
            if name in self.brokers or now - self._last_connect.get(name, -retry) < retry:
                continue
            self._last_connect[name] = now
            try:
                broker = connect()
            except Exception as exc:  # noqa: BLE001
                self.alert("error", f"{name} indisponible : {exc}", key=f"connect:{name}")
                continue
            self.brokers[name] = broker
            rows = self._j("open_positions") or []
            for row in rows:
                if row["platform"] == name and hasattr(broker, "adopt_journal_row"):
                    broker.adopt_journal_row(row)
            self.alert("info", f"{name} connecté ({len(rows)} position(s) reprise(s))",
                       key=f"connect:{name}")
            self._check_account_currency(name, broker)

    def _check_account_currency(self, name: str, broker) -> None:
        """A10 : capital, risque et minimums sont calculés en USD (CDC §2). Compte dans une
        autre devise -> alerte ; en mode réel, marchés de la plateforme mis en pause."""
        currency = str(getattr(broker, "account_currency", "") or "").upper()
        if currency in ("", ACCOUNT_CURRENCY):
            return
        rate, why = 0.0, "cours invalide"
        try:
            # P2 du CDC : conversion en USD au cours du moment (Capital.com)
            rate = float(broker.usd_rate(currency))
        except Exception as exc:  # noqa: BLE001 - conversion impossible : prudence ci-dessous
            why = type(exc).__name__
        if math.isfinite(rate) and rate > 0:
            self.alert("info", f"{name} : compte en {currency}, capital converti en "
                               f"{ACCOUNT_CURRENCY} (1 {currency} = {rate:.4f} "
                               f"{ACCOUNT_CURRENCY})", key=f"devise:{name}")
            return
        self.alert("critical", f"{name} : compte en {currency}, pas en {ACCOUNT_CURRENCY}, et "
                               f"conversion impossible ({why}) — tailles et risques faussés",
                   key=f"devise:{name}")
        if self.settings.mode == "live":
            for m in self.settings.markets:
                if m.platform == name:
                    self._pause(m.symbol, f"devise du compte {currency} (attendu "
                                          f"{ACCOUNT_CURRENCY})")

    def _read_wallets(self, name: str, broker) -> None:
        """Affichage seul, en réel, toutes les 5 min au plus ; un échec ne bloque rien."""
        read = getattr(broker, "wallet_totals", None)
        if read is None or self.settings.mode != "live":
            return
        now = self._clock()
        if now - self._wallets_ts.get(name, float("-inf")) < 300:
            return
        self._wallets_ts[name] = now
        try:
            self.wallets[name] = read()
        except Exception as exc:  # noqa: BLE001
            self.alert("warning", f"{name} : portefeuilles illisibles ({exc})",
                       key=f"wallets:{name}")

    def _read_equity(self) -> None:
        for name, broker in self.brokers.items():
            self._read_wallets(name, broker)
            try:
                limit = self.settings.engine.uncertain_order_pause_minutes * 60
                # 30 min au plus : au-delà, les disjoncteurs jugent de nouveau (audit du 18 nov.)
                uncertain = [o for o in (self._j("orders", "uncertain") or [])
                             if o["platform"] == name
                             and self._clock() - float(o.get("created_ts") or 0) < limit]
                if uncertain:
                    # M4-b : un ordre incertain (achat peut-être exécuté) fausse le capital lu :
                    # il n'est ni retenu ni évalué par les disjoncteurs tant qu'il n'est pas
                    # résolu (entrées refusées entre-temps : capital non confirmé, M9)
                    self._equity_why[name] = f"{len(uncertain)} ordre(s) incertain(s) non résolus"
                    self.alert("warning", f"{name} : capital non évalué tant que "
                                          f"{len(uncertain)} ordre(s) incertain(s) ne sont pas "
                                          "résolus", key=f"equity_uncertain:{name}")
                    # audit du 30 nov. : la baisse reste surveillée sur une BORNE HAUTE (capital
                    # lu + valeur des ordres incertains comme s'ils étaient exécutés) : une vraie
                    # chute déclenche l'arrêt de sécurité même pendant l'incertitude
                    bound = broker.equity() + sum(
                        float(o["qty"]) * max(broker.quote(o["market"])) for o in uncertain)
                    self._breaker_events(name, self.breakers.check_drawdown_bound(name, bound))
                    continue
                value = broker.equity()
                events = self.breakers.update_equity(name, value, self._movement_ok(name))
                self._breaker_events(name, events)
                if "lecture_a_confirmer" in events:
                    # K1 : lecture aberrante non confirmée -> ni capital courant, ni journal
                    # (sinon l'analyste des risques verrait un faux plus haut ou une fausse chute)
                    self.unconfirmed_equity[name] = value
                    self._equity_why[name] = f"lecture {value:.4f} non confirmée (nulle ou variation > 10 %)"
                    continue
                self.equity[name] = value
                self._equity_ts[name] = self._clock()      # T8 : dernière lecture confirmée
                self._equity_why.pop(name, None)
                # 23 déc. : une alerte identique n'est signalée qu'une fois ; après une lecture
                # retenue, la prochaine panne ou variation doit de nouveau être visible
                self._last_alerts.pop(f"equity:{name}", None)
                self._last_alerts.pop(f"confirm:{name}", None)
                self._save_equity(name, value)
            except Exception as exc:  # noqa: BLE001
                self._equity_why[name] = f"lecture en échec ({type(exc).__name__})"
                self.alert("error", f"{name} : capital illisible ({exc})", key=f"equity:{name}")

    def _repatriate_earn(self) -> None:
        """27 déc. (DÉCISION DU PROPRIÉTAIRE) : si de l'argent dort en Earn FLEXIBLE (USDT/USDC),
        le robot en remet sur le Spot de son compte, jusqu'au plafond configuré, pour pouvoir
        trader. Jamais de retrait, jamais un autre actif. Prudence : réel seulement, robot actif
        et autonome, rien d'arrêté, AUCUNE position ouverte sur Binance (sinon la variation du
        capital serait confondue avec un gain), un seul rachat par 30 min (lu dans le journal :
        un redémarrage ne le répète pas) ; un statut incertain n'est jamais renvoyé."""
        cfg = self.settings.engine
        broker = self.brokers.get("binance")
        if (self.settings.mode != "live" or not cfg.rapatrier_earn or broker is None
                or not hasattr(broker, "earn_flexible")):
            return
        if self.control.get("halt") or self.status() != "actif" or not self.autonomous():
            return
        if any(r["platform"] == "binance" for r in self._open_rows()):
            return
        now = self._clock()
        try:
            last = float(self._j("get_state", "earn:dernier_rachat") or 0)
        except ValueError:
            last = now                       # état illisible : on ne rachète pas
        if now - last < EARN_REDEEM_PAUSE_S:
            return
        plafond = cfg.rapatrier_earn_plafond_usd
        try:
            besoin = plafond - broker.spot_quote_total()
            if besoin < EARN_MIN_USD:
                return                       # le Spot suffit déjà
            rows = [r for r in broker.earn_flexible() if r["amount"] >= EARN_MIN_USD]
            if not rows:
                return
            row = rows[0]
            montant = min(row["amount"], besoin, plafond)
            if montant < EARN_MIN_USD:
                return
            # noté AVANT l'appel : même si la réponse est perdue, rien n'est renvoyé avant 30 min
            self._j("set_state", "earn:dernier_rachat", str(now))
            broker.redeem_flexible_to_spot(row["productId"], row["asset"], montant, plafond)
        except Exception as exc:  # noqa: BLE001 - une erreur ici n'arrête jamais le robot
            self._j("set_state", "earn:dernier_rachat", str(now))
            self.alert("warning", f"binance : rapatriement Earn → Spot impossible ({exc}). "
                                  "Vérifiez que la clé API a la permission « Spot & Margin Trading » "
                                  "ou remettez l'argent sur le Spot à la main.",
                       key="earn:echec")
            return
        self._last_alerts.pop("earn:echec", None)
        self.alert("info", f"binance : {montant:.2f} {row['asset']} remis d'Earn flexible sur le "
                           f"Spot pour pouvoir trader (plafond {plafond:g} $). Capital relu au "
                           "prochain cycle.", key=f"earn:ok:{int(now)}")

    def _movement_ok(self, name: str) -> bool:
        """Un écart de capital ne peut être un mouvement du propriétaire (dépôt, retrait, Earn)
        que sans position ouverte, ni maintenant ni à la lecture précédente, et sans trade
        clôturé depuis (sinon un gain ou une perte passerait pour un mouvement). Les ordres
        incertains sont déjà écartés plus haut. Journal illisible : jamais."""
        has_position = any(r["platform"] == name for r in self._open_rows())
        had_position = self._had_position.get(name, False)
        self._had_position[name] = has_position
        if has_position or had_position:
            return False
        trades = self._j("trades_since", self._equity_ts.get(name, self._clock() - 3600))
        if trades is None:
            return False
        return not any(t["platform"] == name for t in trades)

    def _resolve_uncertain(self, now: int) -> None:
        if self.journal is None:
            return
        if not self._pending_checked:
            self._pending_to_uncertain()
        report = resolve_uncertain(self.journal, self.brokers, now,
                                   self.settings.engine.uncertain_order_pause_minutes * 60,
                                   alert=self.alert)
        self.blocked = set(report.blocked)
        for market in report.paused:
            self._pause(market, "ordre incertain non résolu")

    def _pending_to_uncertain(self) -> None:
        """Audit trading n° 3 : au démarrage, un ordre encore « pending » vient d'un arrêt
        brutal (les ordres partent dans le fil du moteur) : il a peut-être été exécuté. Il
        devient « incertain » : recherché par identifiant client, compté dans les plafonds,
        jamais renvoyé."""
        try:
            pending = self.journal.orders("pending") if self.journal is not None else []
        except JournalUnavailable:
            return                              # nouvel essai au prochain cycle
        for o in pending:
            self._j("save_order", client_id=o["client_id"], platform=o["platform"],
                    market=o["market"], side=o["side"], qty=o["qty"], status="uncertain")
            self.alert("warning", f"{o['market']} : ordre {o['client_id']} interrompu par un "
                                  "arrêt du robot — recherché comme ordre incertain")
        self._pending_checked = True

    def _open_rows(self) -> list[dict]:
        rows = self._j("open_positions")
        if rows is not None:
            return rows
        # journal indisponible : les positions restent gérées depuis la mémoire des brokers
        out = []
        for name, broker in self.brokers.items():
            for p in broker.positions():
                out.append({"id": p["id"], "platform": name, "market": p["symbol"],
                            "side": p.get("side", "buy"), "qty": p["qty"], "entry": p["entry"],
                            "stop": p["stop"], "target": p["target"], "strategy": ""})
        return out

    def _manage_positions(self) -> None:
        for row in self._open_rows():
            broker = self.brokers.get(row["platform"])
            if broker is None:
                continue
            try:
                status = broker.ensure_stop(row["id"])
                if status in ("closed_by_platform", "closed_no_stop"):
                    self._record_close(row, broker, "stop/objectif plateforme"
                                       if status == "closed_by_platform" else "stop impossible")
                    continue
                if status == "absent_once":
                    # introuvable une fois : fermée seulement à la 2e absence (CDC §6) ;
                    # aucune action ce cycle, pour ne pas compter deux absences d'un coup
                    continue
                if status == "replaced":
                    self.alert("warning", f"{row['market']} : stop reposé chez la plateforme")
                    self._save_protection(row, broker)
                self._track(row, broker)
                if self._trail(row, broker) == "closed_by_platform":
                    continue                        # constaté et enregistré au cycle suivant
                reason = self._exit_reason(row, broker)
                if reason:
                    broker.close_position(row["id"])
                    self._record_close(row, broker, reason)
            except PositionInconsistent as exc:
                self._pause(row["market"], str(exc))
                self._software_stop(row, broker)
            except Exception as exc:  # noqa: BLE001
                self.alert("error", f"{row['market']} : gestion de la position impossible "
                                    f"({type(exc).__name__}: {exc})", key=f"pos:{row['id']}")
                self._software_stop(row, broker)

    # --- mesure en R, suspension des stratégies (CDC V3 §5, §8) ------------------------------

    def _track(self, row: dict, broker, price: float | None = None) -> dict:
        """Risque de départ (R) et pires / meilleurs prix vus pendant la vie de la position
        (relevés à chaque cycle : approximation). Ne gêne JAMAIS la gestion de la position."""
        state: dict = {}
        with suppress(Exception):
            key = f"r:{row['id']}"
            state = json.loads(self._j("get_state", key) or "{}")
            if not state:
                state = {"risk": abs(float(row["entry"]) - float(row["stop"])),
                         "low": float(row["entry"]), "high": float(row["entry"])}
            if price is None:
                bid, ask = broker.quote(row["market"])
                price = bid if row["side"] == "buy" else ask
            state["low"], state["high"] = min(state["low"], price), max(state["high"], price)
            self._j("set_state", key, json.dumps(state))
        return state

    def _record_stats(self, row: dict, broker, exit_price: float, pnl: float) -> None:
        with suppress(Exception):
            state = self._track(row, broker, exit_price)
            risk = float(state.get("risk") or 0)
            if risk <= 0:
                return
            entry, buy = float(row["entry"]), row["side"] == "buy"
            worst, best = ((state["low"], state["high"]) if buy
                           else (state["high"], state["low"]))
            sign = 1 if buy else -1
            expected = self._j("get_state", f"expected:{row.get('client_id', '')}")
            slip = sign * (entry - float(expected)) / risk if expected else None
            self._j("save_trade_stats", row["id"], row["market"], row.get("strategy", ""), risk,
                    pnl / (risk * row["qty"]), sign * (worst - entry) / risk,
                    sign * (best - entry) / risk, slip)
            self._check_suspension(row.get("strategy", ""), row.get("market", ""))

    def suspensions(self) -> dict[str, str]:
        """Stratégies suspendues : {nom: raison}. Journal illisible : liste vide (les autres
        protections bloquent déjà les entrées sans journal)."""
        try:
            return dict(json.loads(self._j("get_state", SUSPENSIONS_KEY) or "{}"))
        except (ValueError, TypeError):
            return {}

    def _suspension_key(self, name: str) -> str | None:
        """« strategie » (tous ses marchés) ou « strategie@MARCHE » ; None si inconnu."""
        strategy, _, symbol = name.strip().partition("@")
        strategy, symbol = strategy.lower(), symbol.upper()
        if strategy not in REGISTRY:
            return None
        if not symbol:
            return strategy
        known = any(m.symbol == symbol and m.strategy == strategy for m in self.settings.markets)
        return f"{strategy}@{symbol}" if known else None

    def suspend_strategy(self, name: str, reason: str) -> str:
        key = self._suspension_key(name)
        if key is None:
            return (f"Stratégie inconnue. Choix : {', '.join(REGISTRY)}, ou stratégie@MARCHÉ "
                    "pour un seul marché.")
        current = self.suspensions()
        current[key] = reason
        self._j("set_state", SUSPENSIONS_KEY, json.dumps(current))
        self._j("log_event", "warning", f"stratégie {key} suspendue : {reason}")
        return f"Stratégie {key} suspendue : {reason}. Les positions ouvertes restent gérées."

    def reactivate_strategy(self, name: str, note: str) -> str:
        key = self._suspension_key(name) or name
        current = self.suspensions()
        # « breakout » lève aussi les suspensions marché par marché de cette stratégie
        found = [k for k in current if k == key or k.startswith(f"{key}@")]
        if not found:
            return f"{key} n'est pas suspendue."
        if len(note.strip()) < 5:
            return "Une note est obligatoire : /reactiver <stratégie> <pourquoi>."
        for k in found:
            del current[k]
            # la mesure repart d'ici : sans cela la même baisse la suspendrait aussitôt
            self._j("set_state", f"suspension_depart:{k}", str(int(self._clock())))
        self._j("set_state", SUSPENSIONS_KEY, json.dumps(current))
        self._j("log_event", "warning", f"stratégie {key} réactivée : {note.strip()}")
        return f"Stratégie {key} réactivée."

    def _check_suspension(self, strategy: str, symbol: str) -> None:
        """Une stratégie est jugée marché par marché : les pertes de BTC ne coupent pas l'or."""
        key = f"{strategy}@{symbol}"
        current = self.suspensions()
        if strategy not in REGISTRY or strategy in current or key in current:
            return
        since = max(float(self._j("get_state", f"suspension_depart:{k}") or 0)
                    for k in (strategy, key))
        rows = [r for r in self._j("trade_stats") or []
                if r["strategy"] == strategy and r["market"] == symbol and r["ts"] > since]
        report = performance.load_pipeline(self.pipeline_path).get((symbol, strategy)) or {}
        envelope = report.get("monte_carlo") if report.get("verdict") == "ADMISSIBLE" else None
        reason = performance.breach([r["r_multiple"] for r in rows], envelope,
                                    self.settings.risk.suspend_drawdown_r)
        if reason:
            self.suspend_strategy(key, reason)
            self.alert("critical", f"stratégie {key} SUSPENDUE : {reason}")

    def _strategy_block(self, symbol: str) -> str | None:
        """Raison de refuser une entrée à cause de la stratégie du marché."""
        market = next((m for m in self.settings.markets if m.symbol == symbol), None)
        if market is None:
            return None
        current = self.suspensions()
        reason = current.get(market.strategy) or current.get(f"{market.strategy}@{symbol}")
        if reason:
            return f"stratégie {market.strategy} suspendue : {reason}"
        if self.settings.mode == "live" and self.settings.engine.require_admissible:
            report = performance.load_pipeline(self.pipeline_path).get((symbol, market.strategy))
            if not report or report.get("verdict") != "ADMISSIBLE":
                return "stratégie non admissible (validation V3) : pas de position réelle"
        return None

    # --- verrous du RÉEL (mission « sécurité du réel », 22 déc.) ------------------------------------
    # Ils bloquent seulement les NOUVELLES entrées : stops, sorties et réconciliation continuent.

    def _realized_loss(self, since_ts: float) -> float | None:
        """Perte cumulée (positive) des trades fermés depuis `since_ts` ; None si illisible."""
        rows = self._j("trades_since", since_ts)
        if rows is None:
            return None
        return max(0.0, -sum(float(r["pnl"]) for r in rows))

    def _global_locks(self) -> list[dict]:
        """Verrous qui bloquent toute nouvelle entrée RÉELLE : socle, puis limite de perte."""
        if self.settings.mode != "live":
            return []
        cfg = self.settings.engine
        if cfg.socle_requis:
            verdict = socle.verifier(cfg.socle_path)
            if not verdict.rempli or verdict.socle is None:
                return [{"verrou": "socle", "raison": verdict.raison}]
            limite = verdict.socle.limite_perte
            since = socle.debut_du_reel_ts(verdict.socle)
        else:
            # décision du propriétaire (22 déc.) : limite de perte lue dans config.yaml
            limite = socle.LimitePerte(perte_totale_max_usd=cfg.perte_totale_max_usd,
                                       reel_depuis=cfg.reel_depuis)
            since = socle.debut_du_reel_ts_texte(cfg.reel_depuis)
        if since is None:
            return [{"verrou": "limite de perte",
                     "raison": "date de début du réel illisible : aucune entrée"}]
        loss = self._realized_loss(since)
        if loss is None:
            return [{"verrou": "limite de perte",
                     "raison": "pertes réelles illisibles (journal indisponible) : aucune entrée"}]
        if loss >= limite.perte_totale_max_usd:
            return [{"verrou": "limite de perte",
                     "raison": f"perte de {loss:.2f} $ depuis le {limite.reel_depuis} "
                               f"(limite {limite.perte_totale_max_usd:g} $) : aucune entrée"}]
        return []

    def _real_lock(self) -> str | None:
        locks = self._global_locks()
        if not locks:
            return None
        return "; ".join(f"verrou {lock['verrou']} : {lock['raison']}" for lock in locks)

    def _entry_lock(self) -> str | None:
        """Raison de refuser TOUTE nouvelle entrée, quel que soit le chemin : /tout_arreter
        (démo comme réel) puis verrous du réel."""
        halt = self.control.get("halt")
        if halt:
            return f"tout arrêté ({halt}) : /reprendre pour relancer les entrées"
        return self._real_lock()

    def verrous(self) -> list[dict]:
        """Verrous actifs du réel, pour /statut, /health et le tableau de bord (vide en démo)."""
        if self.settings.mode != "live":
            return []
        out = self._global_locks()
        if self.settings.engine.require_admissible:
            with suppress(Exception):             # affichage seulement
                report = performance.load_pipeline(self.pipeline_path)
                non_admis = sorted(
                    m.symbol for m in self.settings.markets if m.enabled
                    and (report.get((m.symbol, m.strategy)) or {}).get("verdict") != "ADMISSIBLE")
                if non_admis:
                    out.append({"verrou": "admissibilité (pipeline V3)",
                                "raison": f"{len(non_admis)} marché(s) non admis : "
                                          f"{', '.join(non_admis)}"})
        return out

    def verrou_perte_txt(self) -> str:
        """Phrase courte pour les alertes : limite de perte en vigueur."""
        cfg = self.settings.engine
        return f"{cfg.perte_totale_max_usd:g} $ depuis le {cfg.reel_depuis}" if not cfg.socle_requis \
            else "du socle"

    def pourquoi(self) -> dict:
        """Tableau de bord : POURQUOI le robot ne prend pas de position (lecture seule, aucune
        décision n'en dépend). `bloquant` = rien ne s'ouvrira tant que ce n'est pas réglé."""
        items: list[dict] = []

        def add(niveau: str, titre: str, detail: str, action: str = "") -> None:
            items.append({"niveau": niveau, "titre": titre, "detail": detail, "action": action})

        labels = {"binance": "Binance", "capital": "Capital.com"}
        # 28 déc. (propriétaire : seul Binance est alimenté) : une plateforme sans capital ne BLOQUE le
        # robot que si aucune autre n'a de capital confirmé ; sinon elle est seulement signalée
        # (règle 5 : une plateforme vide n'empêche jamais de gérer ni de trader les autres).
        avec_capital = [n for n in self.brokers if self.equity.get(n)
                        and any(m.enabled and m.platform == n for m in self.settings.markets)]
        for name in self.brokers:
            marches = [m.symbol for m in self.settings.markets if m.enabled and m.platform == name]
            if not marches or self.equity.get(name):
                continue
            autres = [labels.get(n, n) for n in avec_capital]
            niveau = "attention" if autres else "bloquant"
            suite = (f" Cela n'empêche pas le robot de trader sur {', '.join(autres)}." if autres else "")
            nom = labels.get(name, name)
            wallets = dict(self.wallets.get(name) or {})
            total = sum(wallets.values())
            spot = float(wallets.get("Spot", 0.0))
            if total > 0.01:
                ailleurs = ", ".join(f"{k} {v:.2f} $" for k, v in wallets.items() if k != "Spot")
                add(niveau, f"{nom} : l'argent n'est pas disponible pour trader",
                    f"{total:.2f} $ au total, mais {spot:.2f} $ en USDT sur le Spot"
                    + (f" (ailleurs : {ailleurs})" if ailleurs else "")
                    + f". Le robot ne trade qu'avec le Spot : {', '.join(marches)} sont refusés." + suite,
                    ((f"Le robot remettra lui-même l'argent d'Earn flexible sur le Spot "
                      f"(plafond {self.settings.engine.rapatrier_earn_plafond_usd:g} $), quand il est "
                      "actif, autonome et sans position ouverte. S'il n'y arrive pas : transférez à la "
                      "main (Binance → Portefeuille → Transférer). ")
                     if self.settings.engine.rapatrier_earn and self.settings.mode == "live" else
                     "Transférez l'argent en USDT sur le Spot (Binance → Portefeuille → Transférer). ")
                    + "Désactivez aussi la souscription automatique Earn." if name == "binance" else
                    "Alimentez le compte ou transférez les fonds vers le compte de trading.")
            else:
                add(niveau, f"{nom} : aucun capital lu",
                    f"0 $ disponible : {', '.join(marches)} ne peuvent pas être tradés." + suite,
                    "Alimentez le compte, ou vérifiez la clé API." if not autres else
                    "Rien à faire si vous ne comptez pas trader ces marchés.")
        for v in self.verrous():
            add("bloquant", f"Verrou : {v['verrou']}", v["raison"])
        status = self.status()
        if status != "actif":
            add("bloquant", f"Robot : {status}", "Aucune nouvelle entrée tant que le robot n'est pas actif.",
                "▶ Reprendre, après avoir lu la cause de la pause.")
        for symbol, why in self.paused_markets().items():
            add("bloquant", f"{symbol} en pause", str(why), "▶ Reprendre")
        if self.manual():
            add("attention", "Mode autonome éteint",
                "Le robot ne fait que proposer : aucune position ne s'ouvre sans votre clic.",
                "Activez « Mode autonome » si vous voulez qu'il trade seul.")
        now = self.now()
        refus: dict[str, list] = {}
        signaux = 0
        gagne = (0, 0.0)
        if self.journal is not None:
            for r in self._j("refusals_since", now - 86400) or []:
                cle = str(r["reason"]).split(" (")[0][:100]
                refus.setdefault(cle, []).append(r["market"])
            signaux = self._j("signals_since", now - 86400) or 0
            gagne = self._j("trades_totals") or (0, 0.0)
        for cle, marches in sorted(refus.items(), key=lambda kv: -len(kv[1]))[:3]:
            add("attention", f"Refusé {len(marches)} fois en 24 h", cle)
        if not any(i["niveau"] == "bloquant" for i in items):
            if signaux:
                add("info", "Rien ne bloque le robot",
                    f"{signaux} signal(aux) vu(s) en 24 h ; il ouvre une position quand un signal passe "
                    "tous les contrôles.")
            else:
                add("info", "Rien ne bloque le robot : il attend un signal",
                    "Aucun signal en 24 h. C'est normal : sur Binance, les règles en donnent en moyenne "
                    "0,6 par jour (mesure du 22/12/2026), de façon irrégulière.")
        return {"peut_trader": not any(i["niveau"] == "bloquant" for i in items), "items": items,
                "signaux_24h": int(signaux), "trades_fermes": gagne[0], "gain_net": round(gagne[1], 2)}

    def _announce_locks(self) -> None:
        """Dit quel verrou bloque les entrées réelles, au démarrage puis à chaque changement."""
        if self.settings.mode != "live":
            return
        locks = self.verrous()
        if locks:
            self.alert("critical", "ENTRÉES RÉELLES BLOQUÉES — "
                       + " | ".join(f"{lock['verrou']} : {lock['raison']}" for lock in locks)
                       + ". Les positions ouvertes restent gérées (stops, sorties).",
                       key="verrous")
        else:
            cfg = self.settings.engine
            self.alert("warning", "Entrées réelles AUTORISÉES"
                       + ("" if cfg.socle_requis else " SANS SOCLE (décision du propriétaire du 22/12)")
                       + f" : limite de perte totale {self.verrou_perte_txt()}.", key="verrous")

    def _software_stop(self, row: dict, broker) -> None:
        """Audit trading n° 6 : même quand la vérification du stop chez la plateforme échoue,
        le stop logiciel reste actif (prix acheteur / vendeur contre le stop du journal)."""
        try:
            bid, ask = broker.quote(row["market"])
        except Exception as exc:  # noqa: BLE001 - prix indisponible : rien n'est franchi de sûr
            self.alert("error", f"{row['market']} : stop logiciel non vérifié, prix "
                                f"indisponible ({type(exc).__name__}) — nouvel essai au cycle "
                                "suivant", key=f"swstop-prix:{row['id']}")
            return
        crossed = bid <= row["stop"] if row["side"] == "buy" else ask >= row["stop"]
        if not crossed:
            return
        try:
            broker.close_position(row["id"])
            self._record_close(row, broker, "stop logiciel (stop chez la plateforme incertain)")
        except Exception as exc:  # noqa: BLE001
            self.alert("critical", f"{row['market']} : stop logiciel franchi mais fermeture "
                                   f"impossible ({type(exc).__name__}: {exc})",
                       key=f"swstop:{row['id']}")

    def _trail(self, row: dict, broker) -> str | None:
        """Stop suiveur (P2 du CDC) : à +activate_r R de gain, le stop remonte (au prix
        d'entrée pour 1 R), puis suit le meilleur prix à trail_r R ; il ne recule jamais.
        R = distance initiale entrée-stop, gardée dans le journal (redémarrage compris)."""
        cfg = self.settings.risk.trailing_stop
        if (not cfg.enabled or not hasattr(broker, "update_stop")
                or row.get("strategy") not in cfg.strategies):
            return None
        key = f"trail:{row['id']}"
        state: dict = {}
        if self.journal is not None:
            try:
                raw = self.journal.get_state(key)
            except JournalUnavailable:
                return None          # audit du 18 nov. : jamais de R recalculé sur un stop déplacé
            with suppress(ValueError, TypeError):
                state = json.loads(raw or "{}") or {}
        buy = row["side"] == "buy"
        entry, stop = float(row["entry"]), float(row["stop"])
        r = float(state.get("r") or abs(entry - stop))
        if r <= 0:
            return None
        bid, ask = broker.quote(row["market"])
        price = bid if buy else ask
        # meilleur prix = CLÔTURE de la dernière bougie close, exactement comme le backtest
        # (audit du 18 nov. : sinon la validation mesure un autre système)
        df = broker.candles(row["market"], limit=3)
        if df is None or df.empty:
            return None
        close = float(df["close"].iloc[-1])
        best = float(state.get("best", entry))
        best = max(best, close) if buy else min(best, close)
        if state.get("best") != best or state.get("r") != r:
            self._j("set_state", key, json.dumps({"r": r, "best": best}))
        gain = (best - entry) if buy else (entry - best)
        if gain < cfg.activate_r * r:
            return None
        new = best - cfg.trail_r * r if buy else best + cfg.trail_r * r
        better = new > stop + 0.1 * r if buy else new < stop - 0.1 * r
        valid = new < price if buy else new > price
        if not (better and valid):
            return None
        status = broker.update_stop(row["id"], new)
        if status == "closed_by_platform":
            return status
        if status == "closed_no_stop":            # nouvel et ancien stop refusés : vendue
            self._record_close(row, broker, "stop suiveur impossible : fermée aussitôt")
            return "closed_by_platform"
        if status != "replaced":                  # ancien stop conservé chez la plateforme
            return status
        self._j("update_stop", row["id"], new)
        row["stop"] = new
        self._save_protection(row, broker)       # OCO reposé : nouvel identifiant gardé
        self.alert("info", f"{row['market']} : stop suiveur déplacé à {new:.6g} (gain "
                           f"protégé : +{(new - entry if buy else entry - new) / r:.1f} R)")
        return status

    def _save_protection(self, row: dict, broker) -> None:
        """M2 : nouvel identifiant de l'OCO reposé enregistré dans le journal (sinon, au
        redémarrage, le robot chercherait l'ancien OCO, déjà annulé)."""
        pos = broker.position(row["id"]) or {}
        ref = pos.get("oco_id") or ""
        if ref and ref != row.get("protection_ref"):
            self._j("set_protection", row["id"], ref)

    def _exit_reason(self, row: dict, broker) -> str | None:
        """Stop logiciel (sur le prix acheteur / vendeur) puis sortie anticipée."""
        bid, ask = broker.quote(row["market"])
        if row["side"] == "buy" and bid <= row["stop"]:
            return f"stop logiciel ({bid} ≤ {row['stop']})"
        if row["side"] == "sell" and ask >= row["stop"]:
            return f"stop logiciel ({ask} ≥ {row['stop']})"
        exit_fn = EXITS.get(row.get("strategy", ""))
        if exit_fn is None:
            return None
        df = broker.candles(row["market"], limit=CANDLES)
        if df.empty:
            return None
        ex = exit_fn(df, row, self.settings.strategies.params(row["strategy"]),
                     self.settings.strategies.atr_period)
        return ex.reason if ex else None

    def _record_close(self, row: dict, broker, reason: str) -> None:
        exit_price = None
        with suppress(Exception):               # A6 : prix réellement exécuté d'abord
            exit_price = broker.exit_price(row["id"])
        if not exit_price:                      # inconnu : cotation actuelle (estimation)
            try:
                bid, ask = broker.quote(row["market"])
                exit_price = bid if row["side"] == "buy" else ask
                basis = "cotation actuelle"
            except Exception:  # noqa: BLE001
                exit_price = row["entry"]
                basis = "prix d'entrée, cotation indisponible"
            # démo du 5 déc. : un P&L estimé ne doit jamais passer pour le vrai résultat
            self.alert("warning", f"{row['market']} : prix de sortie réel inconnu, P&L "
                                  f"ESTIMÉ ({basis}) — à vérifier chez {row['platform']}")
        sign = 1 if row["side"] == "buy" else -1
        fees = (row["entry"] + exit_price) * row["qty"] * self._fee_rate(row["platform"])
        pnl = sign * (exit_price - row["entry"]) * row["qty"] - fees
        self._record_stats(row, broker, exit_price, pnl)
        self._j("close_position", row["id"], exit_price, reason)
        self._j("save_trade", row["id"], row["platform"], row["market"], row["side"],
                row["qty"], row["entry"], exit_price, pnl, fees)
        self.alert("info", f"{row['market']} fermée : {reason} (P&L {pnl:+.2f})")
        if pnl < 0:
            self._review_loss(row, broker, reason, pnl, fees)

    def _review_loss(self, row: dict, broker, reason: str, pnl: float, fees: float) -> None:
        """Analyse de chaque trade perdant (2026-11-10) : comment, pourquoi, sources, pistes.
        Ne bloque jamais une fermeture : en cas d'erreur, simple alerte."""
        from tradebot.analysts import loss_review as lr

        try:
            now = self._clock()
            position = dict(row, closed_ts=now, close_reason=reason,
                            opened_ts=row.get("opened_ts") or now)
            with suppress(Exception):            # R initial gardé par le stop suiveur
                trail = json.loads(self._j("get_state", f"trail:{row['id']}") or "{}")
                position["initial_risk_unit"] = float(trail.get("r") or 0) or None
            candle = lr.entry_candle_ts(row.get("client_id", ""))
            decisions = (self._j("decisions_for", row["market"], candle) or []
                         if candle is not None else [])
            candles = None
            with suppress(Exception):
                candles = broker.candles(row["market"], limit=CANDLES)
            verdict = (load_verdicts(self.validation_path) or {}).get(row["market"])
            rv = lr.review_loss(position, {"pnl": pnl, "fees": fees}, decisions, candles,
                                self.news, verdict, now)
            self._j("set_state", f"{lr.STATE_PREFIX}{row['id']}", lr.to_json(rv))
            self.alert("warning", lr.message(rv))
        except Exception as exc:  # noqa: BLE001
            self.alert("error", f"{row['market']} : analyse de la perte impossible "
                                f"({type(exc).__name__}: {exc})")

    def _update_ticker(self, symbol: str, df) -> None:
        """Prix et variation sur 24 bougies d'1 h, pour le bandeau du tableau de bord."""
        if "close" not in df or len(df) < 25:
            return
        if {"close_ts", "open", "high", "low"} <= set(df):
            self.chart[symbol] = df[["close_ts", "open", "high", "low",
                                     "close"]].tail(72).values.tolist()
        price, before = float(df["close"].iloc[-1]), float(df["close"].iloc[-25])
        if math.isfinite(price) and math.isfinite(before) and before > 0:
            self.ticker[symbol] = {"price": price, "change_pct": (price / before - 1) * 100,
                                   "ref": before}

    def _refresh_ticker(self) -> None:
        """Prix du moment à chaque cycle (60 s), comparé à la référence d'il y a 24 h.
        Affichage seul : un échec garde le dernier prix, sans alerte ni effet sur le trading."""
        for market in self.settings.markets:
            known = self.ticker.get(market.symbol)
            broker = self.brokers.get(market.platform)
            if known is None or broker is None or self._banned(market.platform,
                                                               int(self._clock())):
                continue
            with suppress(Exception):
                bid, ask = broker.quote(market.symbol)
                price = (bid + ask) / 2
                if math.isfinite(price) and price > 0:
                    self.ticker[market.symbol] = {
                        "price": price, "ref": known["ref"],
                        "change_pct": (price / known["ref"] - 1) * 100}

    def _decide(self, market) -> None:
        symbol = market.symbol
        broker = self.brokers[market.platform]
        if self._platform_now(broker) < self._next_candle.get(symbol, 0):
            return                                  # A8 : prochaine bougie pas encore close
        df = broker.candles(symbol, limit=CANDLES)
        if df.empty:
            return
        last_ts = int(df["close_ts"].iloc[-1])
        self._next_candle[symbol] = last_ts + CANDLE_S
        self._update_ticker(symbol, df)
        seen = self._j("last_candle_seen", symbol)
        seen = seen if seen is not None else self._seen.get(symbol)
        if seen is not None and last_ts <= seen:
            return                                  # bougie déjà traitée : jamais deux fois
        self._seen[symbol] = last_ts
        self._j("mark_candle_seen", symbol, last_ts)
        if seen is None:
            return                                  # première bougie observée : mémorisée
        if symbol in self.paused or symbol in self.blocked or self.journal is None:
            return
        if self.control["emergency"] or self.control["paused"] or not self._control_loaded:
            return                                  # pause globale, arrêt d'urgence, état inconnu
        causes = self.auto_causes(symbol, market.platform)
        if causes:                                   # D2 : pause automatique (origine)
            self._j("save_decision", symbol, last_ts, "pause", True,
                    "; ".join(f"{c['origin']} : {c['reason']}" for c in causes))
            return
        params = self.settings.strategies.params(market.strategy)
        sig = REGISTRY[market.strategy](df, params, list(market.sides),
                                        self.settings.strategies.atr_period)
        if sig is None:
            return
        self._j("save_signal", symbol, last_ts, market.strategy, sig.side, sig.entry, sig.stop,
                sig.target, sig.reason)
        age = self._platform_now(broker) - last_ts   # R08 : heure de la plateforme
        if age > self.settings.engine.signal_max_age_minutes * 60:
            self._j("save_decision", symbol, last_ts, "moteur", True,
                    f"signal périmé ({int(age // 60)} min après la clôture)")
            return
        refusal = self._engine_checks(symbol, market.platform)
        if refusal:
            self._j("save_decision", symbol, last_ts, "moteur", True, refusal)
            return
        qty, why = self._size(market, broker, sig)
        if qty <= 0:
            self._j("save_decision", symbol, last_ts, "taille", True, why)
            return
        # K5 : les conseillers voient le risque RÉEL du trade (jusqu'à 3 % en petit compte),
        # pas 1 % fixe (amélioration P2 du CDC §11)
        if self._advisors_block(market, sig, df, last_ts, self._real_risk_pct(market, sig, qty)):
            return
        if self.manual():
            self._propose(market, sig, qty, last_ts)
            return
        self._j("save_decision", symbol, last_ts, "moteur", False, "")
        self._open_signal(market, broker, sig, qty, last_ts)

    def _open_signal(self, market, broker, sig, qty: float, last_ts: int) -> None:
        symbol = market.symbol
        if self.journal is None:                  # jamais d'ordre sans journal
            return
        locked = self._entry_lock()               # dernier contrôle avant tout ordre
        if locked:
            self.alert("critical", f"{symbol} : ouverture refusée au dernier contrôle — {locked}")
            return
        with suppress(Exception):                 # prix attendu : mesure du glissement
            bid, ask = broker.quote(symbol)
            self._j("set_state", f"expected:{symbol[:12]}-{last_ts}",
                    str(ask if sig.side == "buy" else bid))
        result = open_trade(self.journal, broker, market.platform, symbol, sig.side, qty,
                            sig.stop, sig.target, f"{symbol[:12]}-{last_ts}",
                            strategy=market.strategy, alert=self.alert)
        if result.status == "opened":
            warning = self._validation_warning(symbol)
            # 28 déc. (propriétaire) : prix d'entrée, stop et objectif dans l'alerte Telegram
            # (le prix d'entrée est celui du signal ; l'exécution peut différer de quelques centièmes)
            sens = "achat" if sig.side == "buy" else "vente"
            self.alert("warning" if warning else "info",
                       f"{symbol} : position ouverte ({sig.reason}) — {sens} {qty:.6g} · "
                       f"entrée ≈ {sig.entry:.6g} · stop {sig.stop:.6g} · objectif {sig.target:.6g}"
                       + (f" — ATTENTION, {warning}" if warning else ""))
        elif result.status == "unprotected":
            self._pause(symbol, f"position {result.position_id} à vérifier ({result.reason})")

    # --- propositions de position (validation du propriétaire) ----------------------------------

    def _propose(self, market, sig, qty: float, candle_ts: int) -> None:
        with self._lock:
            number = self.control["next_sid"]
            self.control["next_sid"] = number + 1
            prop = {"id": f"P{number}", "market": market.symbol, "platform": market.platform,
                    "side": sig.side, "entry": sig.entry, "stop": sig.stop, "target": sig.target,
                    "qty": qty, "risk": abs(sig.entry - sig.stop) * qty, "reason": sig.reason,
                    "candle_ts": candle_ts, "warning": self._validation_warning(market.symbol),
                    "expires": candle_ts + self.settings.engine.proposal_valid_minutes * 60}
            # une seule proposition par marché : la plus récente
            self.control["proposals"] = [p for p in self.control["proposals"]
                                         if p["market"] != market.symbol] + [prop]
            self._save_control()
        self._j("save_decision", market.symbol, candle_ts, "moteur", False,
                f"proposition {prop['id']} à valider")
        self.alert("warning", f"{market.symbol} : PROPOSITION {prop['id']} — "
                              f"{'achat' if sig.side == 'buy' else 'vente'} {qty:g} vers "
                              f"{sig.entry:.6g}, stop {sig.stop:.6g}, objectif {sig.target:.6g} "
                              f"({sig.reason}). "
                              + (f"ATTENTION, {prop['warning']} (stratégie non rentable "
                                 "sur 12 mois). " if prop["warning"] else "")
                              + f"Rien n'est ouvert sans votre validation "
                              f"(tableau de bord ou /valider {prop['id']}).")

    def proposals(self) -> list[dict]:
        now = self._clock()
        with self._lock:
            return [dict(p) for p in self.control["proposals"] if p["expires"] > now]

    def validate_proposal(self, pid: str) -> str:
        pid = pid.strip().upper()
        if not any(p["id"] == pid for p in self.proposals()):
            return f"Proposition {pid} introuvable ou expirée."
        with self._lock:
            self._requests.append({"type": "proposition", "id": pid})
        return f"Proposition {pid} validée : ouverte au prochain cycle, après les contrôles."

    def reject_proposal(self, pid: str) -> str:
        if self._take_proposal(pid.strip().upper()) is None:
            return f"Proposition {pid} introuvable ou déjà traitée."
        return f"Proposition {pid} ignorée."

    def _take_proposal(self, pid: str) -> dict | None:
        """Retire la proposition AVANT tout ordre : un second clic n'envoie jamais rien."""
        with self._lock:
            found = next((p for p in self.control["proposals"] if p["id"] == pid), None)
            if found is not None:
                self.control["proposals"] = [p for p in self.control["proposals"] if p is not found]
                self._save_control()
        return found

    def _apply_proposal(self, pid: str) -> None:
        prop = self._take_proposal(pid)
        if prop is None:
            return
        symbol = prop["market"]
        market = next((m for m in self.settings.markets
                       if m.symbol == symbol and m.enabled), None)
        broker = self.brokers.get(market.platform) if market else None
        if market is None or broker is None or self.journal is None:
            self.alert("warning", f"{symbol} : proposition {pid} refusée — marché, plateforme "
                                  "ou journal indisponible")
            return
        refusal: str | None = None
        if self._platform_now(broker) >= prop["expires"]:
            refusal = "proposition expirée"
        elif self.control["emergency"] or self.control["paused"] or not self._control_loaded:
            refusal = "robot en pause"
        elif symbol in self.paused or symbol in self.blocked:
            refusal = self.paused.get(symbol, "ordre incertain en cours")
        elif self.auto_causes(symbol, market.platform):
            refusal = "; ".join(c["reason"] for c in self.auto_causes(symbol, market.platform))
        elif self._banned(market.platform, int(self._clock())):
            refusal = "IP bannie par la plateforme"
        else:
            refusal = self._engine_checks(symbol, market.platform)
        if refusal is None:
            sig = Signal(prop["side"], prop["entry"], prop["stop"], prop["target"], prop["reason"])
            qty, why = self._size(market, broker, sig)       # taille au prix ACTUEL
            refusal = why if qty <= 0 else None
        if refusal:
            self.alert("warning", f"{symbol} : proposition {pid} refusée — {refusal}")
            return
        df = broker.candles(symbol, limit=CANDLES)
        if self._advisors_block(market, sig, df, prop["candle_ts"],
                                self._real_risk_pct(market, sig, qty)):
            return
        self._open_signal(market, broker, sig, qty, prop["candle_ts"])

    def _platform_now(self, broker) -> float:
        """R08 / R10 : heure de la plateforme quand elle est connue (horloge du VPS décalée),
        sinon horloge locale."""
        try:
            value = float(broker.server_now())
        except Exception:  # noqa: BLE001 - méthode absente ou en panne : horloge locale
            return self.now()
        return value if math.isfinite(value) and value > 0 else self.now()

    # --- mode autonome (bouton du propriétaire) -------------------------------------------------

    def autonomous(self) -> bool:
        return not self.settings.engine.owner_validation or bool(self.control.get("autonomous"))

    def manual(self) -> bool:
        return not self.autonomous()

    def set_autonomous(self, active: bool) -> str:
        """Activé : le robot ouvre seul, dans les limites de risque. Désactivé : il propose.
        L'état est enregistré (conservé au redémarrage) ; illisible = manuel."""
        with self._lock:
            if active and (self.control["emergency"] or not self._control_loaded):
                return "Mode autonome refusé : arrêt d'urgence en cours ou état illisible."
            self.control["autonomous"] = bool(active)
            if active:
                self.control["proposals"] = []
            self._save_control()
        message = "MODE AUTONOME activé" if active else "MODE MANUEL activé"
        self.alert("warning", message)
        return message

    def _validation_warning(self, symbol: str) -> str:
        """En réel : texte si le marché n'a pas passé la validation sur 12 mois, sinon ""."""
        if self.settings.mode != "live":
            return ""
        verdict = (load_verdicts(self.validation_path) or {}).get(symbol, "absente")
        return "" if verdict == "OK" else f"validation historique : {verdict}"

    def _engine_checks(self, symbol: str, platform: str, forced: bool = False) -> str | None:
        # garde-fou de rentabilité (2026-11-10) : en RÉEL, seul un marché validé « OK »
        # (rentable sur 12 mois, frais compris) est tradé ; en démo, tout continue
        # 14 déc. (propriétaire) : le verdict ne bloque plus, ni en validation ni en mode
        # autonome (décision explicite) ; il reste affiché et signalé à l'ouverture
        # 22 déc. : verrous du réel et /tout_arreter d'abord, pour TOUS les chemins d'entrée
        # (signal automatique, bouton autonome, proposition validée, ouverture forcée)
        locked = self._entry_lock()
        if locked:
            return locked
        blocked = self._strategy_block(symbol)
        if blocked:
            return blocked
        warning = self._validation_warning(symbol)
        if warning and not self.settings.engine.owner_validation:
            return f"marché non validé en mode réel ({warning})"
        # T8 : capital non confirmé récemment (lecture en panne ou « à confirmer ») : les
        # disjoncteurs ne sont plus mesurés -> aucune entrée
        seen = self._equity_ts.get(platform)
        if seen is None or self._clock() - seen > 2 * self.settings.cycle_seconds + 5:
            age = "jamais lu depuis le démarrage" if seen is None \
                else f"dernière lecture confirmée il y a {self._clock() - seen:.0f} s"
            why = self._equity_why.get(platform, "aucune lecture refusée enregistrée")
            return (f"capital non confirmé récemment : disjoncteurs non mesurés "
                    f"({age} ; limite {2 * self.settings.cycle_seconds + 5} s ; {why})")
        rows = self._open_rows()
        if any(r["market"] == symbol for r in rows):
            return "position déjà ouverte sur ce marché"
        trades_today = self._j("count_opened_since", utc_midnight(self._clock()))
        uncertain = self._j("orders", "uncertain")
        if trades_today is None or uncertain is None:
            return "journal indisponible : nombre de trades du jour inconnu"
        # M9 : un ordre incertain est peut-être une position ouverte : il compte dans les
        # plafonds (positions, forex, trades du jour) tant qu'il n'est pas résolu
        rows = rows + [{"platform": o["platform"], "market": o["market"]} for o in uncertain]
        if any(o["market"] == symbol for o in uncertain):
            return "ordre incertain en cours sur ce marché"
        return self.breakers.can_enter(platform, rows, trades_today + len(uncertain),
                                       forced=forced)

    def _breaker_events(self, platform: str, events: list[str]) -> None:
        for ev in events:
            if ev == "pause_jour":
                self.alert("critical", f"{platform} : perte du jour >= "
                                       f"{self.settings.risk.daily_loss_pct:g} %, entrées en "
                                       "pause jusqu'à demain (UTC)")
            elif ev == "pause_semaine":
                self.alert("critical", f"{platform} : perte de la semaine >= "
                                       f"{self.settings.risk.weekly_loss_pct:g} %, entrées en "
                                       "pause jusqu'à lundi (UTC)")
            elif ev == "reprise_semaine":
                self.alert("info", f"{platform} : nouvelle semaine, entrées reprises")
            elif ev == "reprise_jour":
                self.alert("info", f"{platform} : nouveau jour UTC, entrées reprises")
            elif ev == "mouvement_detecte":
                self.alert("warning", f"{platform} : le capital a changé sans aucun trade : dépôt, "
                                      "retrait ou virement (Earn…), ni gain ni perte. Références "
                                      "ajustées dans la même proportion")
            elif ev == "regle1":
                self._rule1(platform)
            elif ev == "plancher":
                self._floor(platform)
            elif ev == "etat_corrompu":
                self._add_cause(rules.SYSTEME, platform, rules.ALL_MARKETS,
                                "état des disjoncteurs illisible : vérifier puis ▶ Reprendre")
            elif ev == "etat_inconnu":
                self.alert("critical", f"{platform} : état des disjoncteurs illisible (journal) "
                                       "— entrées refusées jusqu'au retour du journal",
                           key=f"breakers_unknown:{platform}")
            elif ev == "lecture_a_confirmer":
                self.alert("warning", f"{platform} : variation du capital > "
                                      f"{self.settings.risk.equity_drop_confirm_pct:g} % à "
                                      "confirmer au prochain cycle", key=f"confirm:{platform}")

    def _close_orphans(self, name: str, broker, reason: str) -> list[str]:
        """Audit du 30 nov. : l'arrêt d'urgence et l'arrêt de sécurité fermaient seulement les
        positions du journal. Ferme aussi les positions DU ROBOT absentes du journal : suivies
        par la plateforme (journal qui a refusé l'écriture) ou réapparues chez Capital.com après
        2 absences (M8). Les positions ouvertes à la main ne sont jamais touchées (CDC §6).
        Renvoie les marchés encore ouverts (nouvel essai au cycle suivant)."""
        known = {r["id"] for r in self._open_rows()}
        orphans = [(p["id"], p["symbol"], False) for p in broker.positions()
                   if p.get("status") != "closed" and p["id"] not in known]
        if hasattr(broker, "reappeared_positions"):
            try:
                orphans += [(p["deal_id"], p["epic"], True) for p in broker.reappeared_positions()]
            except Exception as exc:  # noqa: BLE001
                self.alert("error", f"{name} : positions réapparues illisibles ({exc})",
                           key=f"orphelins:{name}")
                return [f"{name} (liste illisible)"]
        remaining = []
        for pid, market, reappeared in orphans:
            try:
                if reappeared:
                    broker.close_reappeared(pid)
                else:
                    broker.close_position(pid)
                self.alert("critical", f"{market} : position {pid} du robot absente du journal "
                                       f"fermée ({reason})", key=f"orphelin:{pid}")
            except Exception as exc:  # noqa: BLE001
                remaining.append(market)
                self.alert("error", f"{market} : position {pid} du robot hors journal, fermeture "
                                    f"impossible ({exc}) — nouvel essai au prochain cycle",
                           key=f"orphelin:{pid}")
        return remaining

    # --- règles automatiques de pause (décision D2, 30 nov.) -----------------------------------

    def auto_causes(self, symbol: str, platform: str) -> list[dict]:
        """Causes automatiques (règles 1, 2, plancher, système) qui bloquent ce marché."""
        with self._lock:
            return [dict(c) for c in rules.matching(self.control["auto"], platform, symbol)]

    def pause_causes(self) -> list[dict]:
        """Toutes les causes de pause actives, avec leur origine (tableau de bord, /statut)."""
        now = self._clock()
        out = []
        with self._lock:
            if self.control["paused"]:
                out.append({"origin": self.control.get("paused_origin") or rules.MANUELLE,
                            "cible": "tout", "reason": self.control["paused"],
                            "auto": False, "until": None})
            for market, reason in self.paused.items():
                out.append({"origin": rules.SYSTEME, "cible": market, "reason": reason,
                            "auto": False, "until": None})
            for c in self.control["auto"]:
                cible = c["platform"] if c["market"] == rules.ALL_MARKETS else c["market"]
                out.append({"origin": c["origin"], "cible": cible, "reason": c["reason"],
                            "auto": c["origin"] in rules.AUTO_LIFT, "until": c.get("until")})
        for name in self.brokers:
            try:
                st = self.breakers._state(name)
                if st.paused_day == utc_day(now):
                    out.append({"origin": rules.PERTE_JOUR, "cible": name,
                                "reason": f"perte du jour >= {self.settings.risk.daily_loss_pct:g} %",
                                "auto": True, "until": utc_midnight(now) + 86_400})
            except Exception as exc:  # noqa: BLE001 - affichage seulement
                self.alert("error", f"{name} : perte du jour illisible ({type(exc).__name__})",
                           key=f"causes:{name}")
        return out

    def _add_cause(self, origin: str, platform: str, market: str, reason: str,
                   until: float | None = None) -> bool:
        """Ajoute une cause (une seule par origine et par cible). Jamais de fermeture."""
        with self._lock:
            if rules.has_cause(self.control["auto"], origin, platform, market):
                return False
            self.control["auto"].append(rules.make_cause(origin, platform, market, reason,
                                                         self._clock(), until))
            self._save_control()
        self._j("log_event", "warning", f"pause {origin} : {market if market != rules.ALL_MARKETS else platform} — {reason}")
        return True

    def _remove_cause(self, origin: str, platform: str, market: str) -> None:
        with self._lock:
            self.control["auto"] = [c for c in self.control["auto"]
                                    if not (c["origin"] == origin and c["platform"] == platform
                                            and c["market"] == market)]
            self._save_control()

    def _platform_markets(self, platform: str) -> list[str]:
        return [m.symbol for m in self.settings.markets
                if m.enabled and m.platform == platform]

    def _event(self, level: str, kind: str, target: str, title: str, platform: str,
               markets: list[str], cause: str, next_step: str) -> None:
        """Alerte + analyse détaillée (Telegram et historique du tableau de bord), avec
        anti-répétition par type et par cible."""
        key = f"regle:{kind}:{target}"
        now = self._clock()
        last = self._rule_alert_ts.get(key)
        if last is not None and \
                now - last < self.settings.risk.rules.alert_min_interval_minutes * 60:
            return
        self._rule_alert_ts[key] = now
        try:
            text = event_report.report(self, title, platform, markets, cause, next_step,
                                       self.writer)
        except Exception as exc:  # noqa: BLE001 - l'alerte part toujours, même sans analyse
            text = f"ÉVÉNEMENT : {title}\nCause : {cause}\nSuite : {next_step} " \
                   f"(analyse indisponible : {type(exc).__name__})"
        self.alert(level, text)                  # l'alerte part TOUJOURS en premier
        self._save_analysis(kind, title, text)

    def _save_analysis(self, kind: str, title: str, text: str) -> None:
        """Historique des analyses consultable au tableau de bord (50 dernières)."""
        try:
            with self._lock:
                self._analyses = (self._analyses + [{"ts": float(self._clock()), "type": kind,
                                                     "titre": title, "texte": text}])[-50:]
                data = json.dumps(self._analyses, default=str)
        except (TypeError, ValueError) as exc:     # jamais bloquant pour le moteur
            self._j("log_event", "error", f"historique des analyses non enregistré ({exc})")
            return
        self._j("set_state", "analyses", data)

    def _load_analyses(self) -> list[dict]:
        raw = self._j("get_state", "analyses")
        try:
            data = json.loads(raw) if raw else []
        except ValueError:
            return []
        return [a for a in data if isinstance(a, dict)][-50:] if isinstance(data, list) else []

    def analyses(self) -> list[dict]:
        with self._lock:
            return list(reversed(self._analyses))

    def _rule1(self, platform: str) -> None:
        """Règle 1 : baisse >= max_drawdown_pct -> pause des entrées de chaque marché de la
        plateforme (origine « règle 1 »). Rien n'est fermé."""
        dd = self.breakers.drawdown_pct(platform)
        reason = (f"baisse de {dd:.1f} % depuis le plus haut "
                  f"(seuil {self.settings.risk.max_drawdown_pct:g} %)")
        added = [m for m in self._platform_markets(platform)
                 if self._add_cause(rules.REGLE1, platform, m, reason)]
        self._event("critical", "regle1", platform, f"{platform} : RÈGLE 1 — perte de "
                    f"{self.settings.risk.max_drawdown_pct:g} % atteinte", platform,
                    self._platform_markets(platform), reason,
                    f"nouvelles entrées en pause ({', '.join(added) or 'déjà en pause'}) ; "
                    "aucune position fermée, les stops restent chez la plateforme ; reprise "
                    "automatique de chaque marché quand sa baisse s'arrête (test à chaque "
                    "bougie 1 h)")

    def _floor(self, platform: str) -> None:
        """Plancher : pause de toute la plateforme, SANS reprise automatique. Le robot peut
        recommander l'arrêt d'urgence, jamais l'exécuter."""
        reason = self.breakers.floor_reached(platform) or "plancher atteint"
        self._add_cause(rules.PLANCHER, platform, rules.ALL_MARKETS, reason)
        self._event("critical", "plancher", platform,
                    f"⚠️ {platform} : PLANCHER DE SÉCURITÉ atteint (seuil "
                    f"{self.settings.risk.rules.floor_pct:g} %)", platform,
                    self._platform_markets(platform), reason,
                    "entrées en pause sans reprise automatique : seul ▶ Reprendre la lève ; "
                    "aucune position fermée. Recommandation : si la baisse continue ou si vous "
                    "doutez de la stratégie, envisagez ■ ARRÊT D'URGENCE (fermeture de tout) — "
                    "le robot ne le déclenchera jamais lui-même")

    def _apply_rules(self, now: int) -> None:
        """Étape « règles » du cycle : conversion d'un ancien arrêt de sécurité, reprise
        automatique (règles 1 et 2), détection de la règle 2."""
        self._convert_legacy_safety_stop()
        self._lift_recovered(now)
        self._check_rule2(now)
        self._check_gains()

    def _convert_legacy_safety_stop(self) -> None:
        """Ancien arrêt de sécurité enregistré (avant D2) -> pause « règle 1 » ; état corrompu
        -> pause « système » (reprise manuelle). Rien n'est fermé."""
        if self._legacy_checked:
            return
        for name in self.brokers:
            reason = self.breakers.safety_stopped(name)
            if not reason:
                continue
            if reason.startswith("état des disjoncteurs illisible"):
                self._add_cause(rules.SYSTEME, name, rules.ALL_MARKETS, reason)
                continue
            for m in self._platform_markets(name):
                self._add_cause(rules.REGLE1, name, m, f"ancien arrêt de sécurité : {reason}")
            st = self.breakers._state(name)
            st.safety_stop = ""
            st.rule1_ref = st.last or st.rule1_ref
            self.breakers._save(name)
        self._legacy_checked = bool(self.brokers)

    def _recovery_candles(self, broker, symbol: str):
        r = self.settings.risk.rules
        need = max(r.recovery_lookback_candles + r.recovery_ma_period,
                   r.recovery_ma_period + r.recovery_slope_candles) + 5
        return broker.candles(symbol, limit=need)

    def _lift_recovered(self, now: int) -> None:
        """Reprise automatique (règles 1 et 2 SEULEMENT) quand la baisse du marché s'est
        arrêtée. Une pause manuelle, système, plancher ou d'arrêt d'urgence n'est jamais levée
        ici ; le marché ne retrade que si plus AUCUNE cause n'est active."""
        r = self.settings.risk.rules
        with self._lock:
            candidates = [dict(c) for c in self.control["auto"]
                          if c["origin"] in rules.AUTO_LIFT and c["market"] != rules.ALL_MARKETS]
        for c in candidates:
            if c.get("until") is not None and now < c["until"]:
                continue                              # règle 2 : journée de pause en cours
            broker = self.brokers.get(c["platform"])
            if broker is None:
                continue
            try:                                      # un marché illisible n'arrête pas les autres
                df = self._recovery_candles(broker, c["market"])
            except Exception as exc:  # noqa: BLE001 - bougies illisibles : reste en pause
                self.alert("error", f"{c['market']} : test « baisse arrêtée » impossible "
                                    f"({type(exc).__name__}) — reste en pause",
                           key=f"regles:{c['market']}")
                continue
            last_ts = int(df["close_ts"].iloc[-1]) if len(df) else 0
            key = f"{c['origin']}:{c['platform']}:{c['market']}"
            if self._rule_checked.get(key) == last_ts:
                continue                              # une seule vérification par bougie
            self._rule_checked[key] = last_ts
            stopped, detail = rules.decline_stopped(df, r.recovery_lookback_candles,
                                                    r.recovery_ma_period, r.recovery_slope_candles)
            self._j("save_decision", c["market"], last_ts, c["origin"], not stopped,
                    ("baisse arrêtée : " if stopped else "baisse qui continue : ") + detail)
            if not stopped:
                if c["origin"] == rules.REGLE2 and c.get("until") is not None:
                    self._event("warning", "regle2_continue", c["market"],
                                f"{c['market']} : RÈGLE 2 — la baisse continue", c["platform"],
                                [c["market"]], f"journée de pause terminée ; {detail}",
                                "reste en pause ; nouveau test « baisse arrêtée » à chaque "
                                "bougie 1 h")
                continue
            self._remove_cause(c["origin"], c["platform"], c["market"])
            others = self.auto_causes(c["market"], c["platform"])
            blocked = bool(others or self.control["paused"] or self.control["emergency"]
                           or c["market"] in self.paused)
            self._save_analysis("reprise", f"{c['market']} : {c['origin']} levée", detail)
            self.alert("info", f"{c['market']} : {c['origin']} levée — baisse arrêtée ({detail}). "
                               + ("Le marché reste en pause : "
                                  + ", ".join(sorted({o['origin'] for o in others}
                                                     | ({self.control.get('paused_origin') or rules.MANUELLE}
                                                        if self.control['paused'] else set())))
                                  if blocked else "Entrées de nouveau permises sur ce marché."))

    def _check_rule2(self, now: int) -> None:
        """Règle 2 : `down_days` clôtures journalières en baisse d'affilée (heure d'Abidjan),
        par actif, sur le solde de la plateforme, ou les deux. Évaluée une fois par jour."""
        r = self.settings.risk.rules
        offset = rules.TIMEZONE_OFFSET_H[r.timezone]
        today = utc_day(now + offset * 3600)
        until = now + r.down_days_pause_hours * 3600
        done = self.control.setdefault("rule2_day", {})
        if r.down_days_scope in ("actif", "les_deux"):
            for market in self.settings.markets:
                if not market.enabled or market.platform not in self.brokers:
                    continue
                if done.get(market.symbol) == today:
                    continue
                try:
                    df = self.brokers[market.platform].candles(
                        market.symbol, limit=24 * (r.down_days + 2))
                except Exception as exc:  # noqa: BLE001 - nouvel essai au cycle suivant
                    self.alert("error", f"{market.symbol} : règle 2 non évaluée "
                                        f"({type(exc).__name__}), nouvel essai",
                               key=f"regle2:{market.symbol}")
                    continue
                if df is None or df.empty:
                    continue                          # pas de données : jamais « faite »
                streak = rules.down_streak(rules.daily_closes(df, now, offset))
                with self._lock:
                    done[market.symbol] = today
                    self._save_control()
                if streak >= r.down_days:
                    self._rule2(market.platform, [market.symbol],
                                f"{streak} clôtures journalières en baisse d'affilée", until)
        if r.down_days_scope in ("compte", "les_deux"):
            for name in self.brokers:
                key = f"solde:{name}"
                if done.get(key) == today:
                    continue
                points = self._j("equity_history", name, int(now) - (r.down_days + 3) * 86_400)
                if points is None:
                    continue
                streak = rules.down_streak(rules.equity_daily_closes(points, now, offset))
                with self._lock:
                    done[key] = today
                    self._save_control()
                if streak >= r.down_days:
                    self._rule2(name, self._platform_markets(name),
                                f"solde {name} : {streak} clôtures journalières en baisse "
                                "d'affilée", until)

    def _rule2(self, platform: str, markets: list[str], reason: str, until: float) -> None:
        added = [m for m in markets if self._add_cause(rules.REGLE2, platform, m, reason, until)]
        if added:
            hours = self.settings.risk.rules.down_days_pause_hours
            self._event("critical", "regle2", ",".join(added),
                        f"RÈGLE 2 — {self.settings.risk.rules.down_days} jours de baisse "
                        "d'affilée", platform, added, reason,
                        f"entrées en pause sur {', '.join(added)} pendant {hours:g} h, puis test "
                        "« baisse arrêtée » avant toute reprise ; aucune position fermée ; "
                        "ouverture forcée possible : /ouvrir <actif>")


    # --- règle 3 : hausse -> suggestions (jamais exécutées sans validation) ---------------------

    def suggestions(self) -> list[dict]:
        with self._lock:
            return [dict(s) for s in self.control["suggestions"]]

    def _new_suggestion(self, row: dict, kind: str, text: str,
                        new_stop: float | None = None) -> dict:
        with self._lock:
            sid = f"S{self.control['next_sid']}"
            self.control["next_sid"] += 1
            s = {"id": sid, "position_id": row["id"], "platform": row["platform"],
                 "market": row["market"], "kind": kind, "new_stop": new_stop, "text": text,
                 "ts": float(self._clock())}
            self.control["suggestions"].append(s)
            self._save_control()
        return s

    def _check_gains(self) -> None:
        """Règle 3 : position (ou solde) en hausse de gain_pct % -> suggestions argumentées,
        une seule fois par position (par palier pour le solde). Rien n'est exécuté."""
        r = self.settings.risk.rules
        self._forget_closed_positions()
        if r.gain_scope in ("position", "les_deux"):
            for row in self._open_rows():
                if row["id"] in self.control["gain_done"]:
                    continue
                broker = self.brokers.get(row["platform"])
                if broker is None:
                    continue
                try:
                    bid, ask = broker.quote(row["market"])
                except Exception as exc:  # noqa: BLE001 - nouvel essai au prochain cycle
                    self.alert("error", f"{row['market']} : hausse non mesurée "
                                        f"({type(exc).__name__})", key=f"hausse:{row['id']}")
                    continue
                price = bid if row["side"] == "buy" else ask
                gain = rules.gain_pct(row["side"], float(row["entry"]), price)
                if gain >= r.gain_pct:
                    with self._lock:
                        self.control["gain_done"].append(row["id"])
                        self._save_control()
                    self._suggest_for(row, price, gain)
        if r.gain_scope in ("solde", "les_deux"):
            for name in self.brokers:
                value = self.equity.get(name)
                if not value:
                    continue
                refs = self.control.setdefault("gain_ref", {})
                ref = refs.get(name) or self._j("first_equity", name) or value
                if name not in refs:
                    with self._lock:
                        refs[name] = ref
                        self._save_control()
                if value >= ref * (1 + r.gain_pct / 100):
                    with self._lock:
                        refs[name] = value              # palier suivant : +gain_pct % de plus
                        self._save_control()
                    self._suggest_balance(name, value, ref)

    def _forget_closed_positions(self) -> None:
        """Suggestions et mémoire d'une position fermée : retirées."""
        ids = {r["id"] for r in self._open_rows()}
        with self._lock:
            kept = [s for s in self.control["suggestions"] if s["position_id"] in ids]
            done = [i for i in self.control["gain_done"] if i in ids]
            if kept == self.control["suggestions"] and done == self.control["gain_done"]:
                return
            self.control["suggestions"], self.control["gain_done"] = kept, done
            self._save_control()

    def _suggest_for(self, row: dict, price: float, gain: float) -> None:
        buy = row["side"] == "buy"
        entry, stop = float(row["entry"]), float(row["stop"])
        made = []
        if (stop < entry) if buy else (stop > entry):
            made.append(self._new_suggestion(
                row, "stop_entree", f"remonter le stop au prix d'entrée ({entry:.6g}) : plus "
                "aucune perte possible sur cette position (hors glissement du stop)", entry))
        half = entry + (price - entry) / 2
        if (half > stop) if buy else (half < stop):
            made.append(self._new_suggestion(
                row, "resserrer", f"resserrer le stop à {half:.6g} : garde la moitié du gain "
                "si le prix se retourne", half))
        made.append(self._new_suggestion(
            row, "conserver", "conserver tel quel : le stop actuel et le stop suiveur "
            "(tendance, cassure) continuent de protéger la position"))
        steps = " ; ".join(f"{s['id']} : {s['text']} → /valider {s['id']}" for s in made)
        self._event("warning", "regle3", row["id"],
                    f"{row['market']} : RÈGLE 3 — position en hausse de {gain:.1f} %",
                    row["platform"], [row["market"]],
                    f"prix {price:.6g} contre une entrée à {entry:.6g} (seuil "
                    f"{self.settings.risk.rules.gain_pct:g} %), stop actuel {stop:.6g}",
                    "suggestions à valider (rien n'est exécuté sans vous) : " + steps
                    + " ; prendre une partie des gains (vente partielle) : pas encore "
                    "disponible")

    def _suggest_balance(self, name: str, value: float, ref: float) -> None:
        made = []
        for row in self._open_rows():
            if row["platform"] != name:
                continue
            buy = row["side"] == "buy"
            entry, stop = float(row["entry"]), float(row["stop"])
            if (stop < entry) if buy else (stop > entry):
                made.append(self._new_suggestion(
                    row, "stop_entree", f"{row['market']} : remonter le stop au prix d'entrée "
                    f"({entry:.6g})", entry))
        steps = " ; ".join(f"{s['id']} : {s['text']} → /valider {s['id']}" for s in made)
        self._event("warning", "regle3_solde", name,
                    f"{name} : RÈGLE 3 — solde en hausse de "
                    f"{(value / ref - 1) * 100:.1f} %", name, self._platform_markets(name)[:1],
                    f"solde {value:.2f} contre {ref:.2f}",
                    "suggestions à valider : " + (steps or "conserver (aucun stop à remonter)"))

    def validate_suggestion(self, sid: str) -> str:
        if sid.strip().upper().startswith("P"):          # /valider P3 : proposition de position
            return self.validate_proposal(sid)
        """Validation du propriétaire (tableau de bord ou Telegram, après confirmation) :
        exécutée par le moteur au cycle suivant."""
        with self._lock:
            s = next((x for x in self.control["suggestions"] if x["id"] == sid), None)
            if s is None:
                return f"Suggestion {sid} introuvable (déjà appliquée ou position fermée)."
            self._requests.append({"type": "suggestion", "id": sid})
        return f"Suggestion {sid} validée : appliquée au prochain cycle (moins d'une minute)."

    def _apply_suggestion(self, sid: str) -> None:
        with self._lock:
            s = next((x for x in self.control["suggestions"] if x["id"] == sid), None)
        if s is None:
            return
        row = next((r for r in self._open_rows() if r["id"] == s["position_id"]), None)
        if row is None or s["kind"] == "conserver":
            self._drop_suggestions(s["position_id"])
            self.alert("info", f"{s['market']} : suggestion {sid} — "
                               + ("position déjà fermée" if row is None else "position conservée"
                                  " telle quelle"))
            return
        broker = self.brokers.get(row["platform"])
        if broker is None:
            self.alert("warning", f"{s['market']} : suggestion {sid} en attente (plateforme "
                                  "déconnectée), nouvel essai au prochain cycle")
            with self._lock:
                self._requests.append({"type": "suggestion", "id": sid})
            return
        new = float(s["new_stop"])
        buy = row["side"] == "buy"
        bid, ask = broker.quote(row["market"])
        price = bid if buy else ask
        better = new > float(row["stop"]) if buy else new < float(row["stop"])
        valid = new < price if buy else new > price
        if not better or not valid:
            self.alert("warning", f"{row['market']} : suggestion {sid} non appliquée — stop "
                                  f"{new:.6g} {'pas meilleur que le stop actuel' if not better else 'du mauvais côté du prix actuel'} "
                                  f"({price:.6g}) ; le stop actuel reste en place")
            return
        status = broker.update_stop(row["id"], new)
        if status == "closed_no_stop":
            self._record_close(row, broker, "nouveau stop refusé : fermée aussitôt")
        elif status == "replaced":
            self._j("update_stop", row["id"], new)
            row["stop"] = new
            self._save_protection(row, broker)
            self.alert("info", f"{row['market']} : suggestion {sid} appliquée — stop déplacé à "
                               f"{new:.6g} chez la plateforme")
        else:
            self.alert("warning", f"{row['market']} : suggestion {sid} — stop non déplacé "
                                  f"({status}), l'ancien stop reste en place")
            return
        self._drop_suggestions(row["id"])

    def _drop_suggestions(self, position_id: str) -> None:
        with self._lock:
            self.control["suggestions"] = [x for x in self.control["suggestions"]
                                           if x["position_id"] != position_id]
            self._save_control()

    # --- ouverture forcée pendant une pause (dérogation du propriétaire) ------------------------

    def request_forced_open(self, symbol: str, side: str) -> str:
        """/ouvrir <actif> [achat|vente] ou bouton du tableau de bord, APRÈS confirmation.
        Ne lève aucune pause ; exécutée par le moteur au cycle suivant."""
        market = next((m for m in self.settings.markets if m.symbol == symbol.upper()), None)
        if market is None or not market.enabled:
            return f"Marché inconnu ou désactivé : {symbol}."
        if side not in market.sides:
            return (f"{market.symbol} : sens {side} non permis "
                    f"({'achat seul' if market.sides == ['buy'] else ', '.join(market.sides)}).")
        if self.control["emergency"]:
            return "Refusé : arrêt d'urgence en cours."
        # refus immédiat et clair (verrous du réel, /tout_arreter, stratégie suspendue ou non
        # admissible), pas seulement au cycle suivant
        locked = self._entry_lock() or self._strategy_block(market.symbol)
        if locked:
            return f"Refusé : {locked}."
        with self._lock:
            self._requests.append({"type": "ouvrir", "symbol": market.symbol, "side": side})
        return (f"Ouverture forcée de {market.symbol} ({'achat' if side == 'buy' else 'vente'}) "
                "demandée : exécutée au prochain cycle, dans le respect des limites (taille, "
                "positions max, mode). La pause reste active pour les autres entrées.")

    def _process_requests(self) -> None:
        with self._lock:
            pending, self._requests = self._requests, []
        for req in pending:
            try:
                if req["type"] == "proposition":
                    self._apply_proposal(req["id"])
                elif req["type"] == "suggestion":
                    self._apply_suggestion(req["id"])
                elif req["type"] == "ouvrir":
                    self._forced_open(req["symbol"], req["side"])
            except Exception as exc:  # noqa: BLE001 - une demande en échec n'arrête rien
                self.alert("error", f"demande {req['type']} impossible : "
                                    f"{type(exc).__name__}: {exc}")

    def _forced_open(self, symbol: str, side: str) -> None:
        market = next(m for m in self.settings.markets if m.symbol == symbol)
        broker = self.brokers.get(market.platform)
        if broker is None or self.journal is None:
            self.alert("warning", f"{symbol} : ouverture forcée impossible (plateforme ou "
                                  "journal indisponible)")
            return
        if self.control["emergency"]:
            self.alert("warning", f"{symbol} : ouverture forcée refusée (arrêt d'urgence)")
            return
        # la dérogation lève les pauses manuelles et automatiques, JAMAIS une cause système
        # (position à vérifier, ordre incertain, état illisible) ni une IP bannie
        system = [c["reason"] for c in self.auto_causes(symbol, market.platform)
                  if c["origin"] == rules.SYSTEME]
        if symbol in self.paused:
            system.append(self.paused[symbol])
        if symbol in self.blocked:
            system.append("ordre incertain en cours")
        if not self._control_loaded or self.control.get("paused_origin") == rules.SYSTEME:
            system.append("état du moteur illisible")
        if self._banned(market.platform, int(self._clock())):
            system.append("IP bannie par la plateforme")
        refusal = "; ".join(system) or self._engine_checks(symbol, market.platform, forced=True)
        if refusal:
            self.alert("warning", f"{symbol} : ouverture forcée refusée — {refusal}")
            return
        df = broker.candles(symbol, limit=300)
        a = float(atr(df, self.settings.strategies.atr_period).iloc[-1])
        p = self.settings.strategies.params(market.strategy)
        bid, ask = broker.quote(symbol)
        buy = side == "buy"
        entry = ask if buy else bid
        dist, reach = p["stop_atr"] * a, p.get("target_atr", p["stop_atr"] * 1.5) * a
        if not (math.isfinite(dist) and dist > 0):
            self.alert("warning", f"{symbol} : ouverture forcée refusée (volatilité illisible)")
            return
        sig = Signal(side, entry, entry - dist if buy else entry + dist,  # type: ignore[arg-type]
                     entry + reach if buy else entry - reach,
                     "ouverture forcée par le propriétaire")
        qty, why = self._size(market, broker, sig)
        if qty <= 0:
            self.alert("warning", f"{symbol} : ouverture forcée refusée — {why}")
            return
        last_ts = int(df["close_ts"].iloc[-1]) if len(df) else int(self._clock())
        locked = self._entry_lock()               # dernier contrôle : en réel, rien ne passe outre
        if locked:
            self.alert("critical", f"{symbol} : ouverture forcée refusée au dernier contrôle — "
                                   f"{locked}")
            return
        # D2 : les analystes AVERTISSENT seulement (le propriétaire décide), décisions journalisées
        warned = self._advisors_block(market, sig, df, last_ts,
                                      self._real_risk_pct(market, sig, qty))
        result = open_trade(self.journal, broker, market.platform, symbol, side, qty, sig.stop,
                            sig.target, f"F{symbol[:10]}-{int(self._clock())}",
                            strategy=market.strategy, alert=self.alert)
        note = " (malgré l'avis contraire d'un analyste, voir l'alerte précédente)" if warned else ""
        if result.status == "opened":
            self.alert("warning", f"{symbol} : OUVERTURE FORCÉE — {qty:g} à {entry:.6g}, stop "
                                  f"{sig.stop:.6g} chez la plateforme, objectif {sig.target:.6g}"
                                  f"{note}. La pause reste active pour les autres entrées."
                                  + (f" ATTENTION, {self._validation_warning(symbol)}."
                                     if self._validation_warning(symbol) else ""))
        elif result.status == "unprotected":
            self._pause(symbol, f"position {result.position_id} à vérifier ({result.reason})")
        else:
            self.alert("warning", f"{symbol} : ouverture forcée {result.status} "
                                  f"({result.reason})")

    def _size(self, market, broker, sig) -> tuple[float, str]:
        equity = self.equity.get(market.platform)
        if not equity:
            return 0.0, "capital inconnu"
        bid, ask = broker.quote(market.symbol)
        # M6 : taille calculée sur le prix ACTUEL (ask à l'achat, bid à la vente), pas sur la
        # clôture du signal ; prix déjà au-delà du stop ou de l'objectif -> aucune entrée
        price = ask if sig.side == "buy" else bid
        inside = (sig.stop < price < sig.target if sig.side == "buy"
                  else sig.target < price < sig.stop)
        if not inside:
            return 0.0, f"prix actuel {price} hors de l'intervalle stop / objectif"
        min_qty = broker.min_qty(market.symbol) if hasattr(broker, "min_qty") else 0.0
        # plafond de 25 % : marge (levier) pour Capital.com, valeur pour Binance (A1)
        leverage = (broker.leverage(market.symbol)
                    if market.platform in FOREX_PLATFORMS and hasattr(broker, "leverage")
                    else 1.0)
        r = self.settings.risk
        fee_rt = 2 * self._fee_rate(market.platform) * price
        return position_size(equity, price, sig.stop, ask - bid, fee_rt,
                             risk_pct=r.risk_per_trade_pct
                             * self.breakers.size_multiplier(market.platform),
                             max_pos_pct=r.max_position_pct,
                             min_qty=min_qty, small_account_max_pct=r.small_account_max_risk_pct,
                             max_spread_to_stop=r.max_spread_to_stop, leverage=leverage)

    def _reconcile(self) -> None:
        """La plateforme fait foi (CDC §6), voir execution/reconciliation.py. Chaque plateforme
        est isolée : une erreur sur l'une n'empêche pas la réconciliation de l'autre."""
        rows = self._open_rows()
        for name, broker in self.brokers.items():
            try:
                findings = reconcile(rows, {name: broker})
            except Exception as exc:  # noqa: BLE001
                self.alert("error", f"{name} : réconciliation impossible ({exc})",
                           key=f"reco:{name}")
                continue
            for f in findings:
                # T10 : chaque constat est isolé (règle 5) : une erreur sur l'un n'empêche
                # jamais de traiter les suivants ni l'autre plateforme
                try:
                    self._apply_finding(name, broker, f)
                except Exception as exc:  # noqa: BLE001
                    self.alert("critical", f"{name} {f.market} : constat de réconciliation non "
                                           f"traité ({type(exc).__name__}: {exc})",
                               key=f"reco_err:{name}:{f.position_id or f.market}")
                    self._pause(f.market or name, "constat de réconciliation non traité")

    def _apply_finding(self, name: str, broker, f) -> None:
        if f.action == "pause_platform":
            for m in self.settings.markets:
                if m.platform == name:
                    self._pause(m.symbol, f.detail)
        elif f.action == "pause_market":
            self._pause(f.market or name, f.detail)
        elif f.action == "recorded":
            pos = broker.position(f.position_id)
            if pos and self.journal is not None:
                record_position(self.journal, name, pos)
            self.alert("warning", f"{name} {f.market} : {f.detail}")
        else:                                   # alert | adopted
            self.alert("warning", f"{name} {f.market} : {f.detail}",
                       key=f"reco:{name}:{f.position_id or f.market}:{f.action}")

    # --- arrêt d'urgence, pause et reprise (commandes du propriétaire, étape 8) --------------

    def _load_control(self) -> dict[str, Any]:
        """M3 / ADV14 : journal illisible au démarrage -> état « non chargé » : entrées
        refusées et relecture à chaque cycle (un arrêt d'urgence enregistré n'est pas oublié)."""
        saved = None
        self._control_loaded = True
        if self.journal is not None:
            try:
                saved = self.journal.get_state("engine")
            except JournalUnavailable:
                self._control_loaded = False
        base: dict[str, Any] = {"emergency": False, "attempts": 0, "paused": "", "markets": {},
                                "paused_origin": "", "auto": [], "rule2_day": {},
                                "suggestions": [], "gain_done": [], "gain_ref": {},
                                "next_sid": 1, "proposals": [], "autonomous": False,
                                "halt": ""}      # /tout_arreter : aucune entrée, même forcée
        if saved:
            try:
                loaded = json.loads(saved)
                if not isinstance(loaded, dict):
                    raise ValueError("état du moteur : objet JSON attendu")
                # R13 : compteur illisible remis à 0 (l'arrêt d'urgence continue) ; tout autre
                # type faux = état illisible (pause prudente)
                if not isinstance(loaded.get("attempts", 0), int) or isinstance(
                        loaded.get("attempts"), bool):
                    loaded["attempts"] = 0
                if not isinstance(loaded.get("emergency", False), bool) or not isinstance(
                        loaded.get("paused", ""), str) or not isinstance(
                        loaded.get("markets", {}), dict):
                    raise ValueError("état du moteur : types inattendus")
                # D2 : causes automatiques et origine de la pause ; illisibles = prudence
                auto = loaded.get("auto", [])
                if not isinstance(auto, list) or not all(rules.valid_cause(c) for c in auto) \
                        or not isinstance(loaded.get("paused_origin", ""), str) \
                        or not isinstance(loaded.get("rule2_day", {}), dict) \
                        or not isinstance(loaded.get("suggestions", []), list) \
                        or not isinstance(loaded.get("gain_done", []), list) \
                        or not isinstance(loaded.get("gain_ref", {}), dict) \
                        or not isinstance(loaded.get("proposals", []), list) \
                        or not isinstance(loaded.get("autonomous", False), bool) \
                        or not isinstance(loaded.get("halt", ""), str):
                    raise ValueError("état du moteur : causes de pause illisibles")
                base.update(loaded)
            except (TypeError, ValueError):
                # audit trading n° 12 : état illisible = prudence, jamais « aucun arrêt » :
                # entrées en pause jusqu'à vérification et /reprendre
                base["paused"] = ("état du moteur illisible dans le journal : vérifier "
                                  "(arrêt d'urgence en cours ?) puis /reprendre")
                base["paused_origin"] = rules.SYSTEME
        if not isinstance(base["markets"], dict):
            base["markets"] = {}
        return base

    def _reload_control(self) -> None:
        loaded = self._load_control()
        if not self._control_loaded:
            return
        with self._lock:
            # fusion prudente : un arrêt d'urgence ou une pause demandés entre-temps restent
            if self.control["emergency"]:
                loaded.update(emergency=True, attempts=self.control["attempts"])
            loaded["paused"] = self.control["paused"] or loaded["paused"]
            loaded["halt"] = self.control.get("halt") or loaded.get("halt", "")   # jamais perdu
            loaded["markets"].update(self.paused)
            known = {(c["origin"], c["platform"], c["market"]) for c in loaded["auto"]}
            loaded["auto"] += [c for c in self.control.get("auto", [])
                               if (c["origin"], c["platform"], c["market"]) not in known]
            self.control.clear()
            self.control.update(loaded)
            self.paused = self.control["markets"]
            self._save_control()
        self.alert("info", "état du moteur relu dans le journal")

    def _save_control(self) -> None:
        if not self._control_loaded:
            # audit trading n° 2 : état non relu (journal en panne au démarrage) : JAMAIS
            # écrit, sinon il écraserait l'arrêt d'urgence enregistré au retour du journal ;
            # les demandes restent en mémoire et sont fusionnées par _reload_control
            return
        with self._lock:                        # A4 : jamais sérialisé pendant une écriture
            # R14 : écrit AUSSI sous verrou : un état plus ancien ne peut jamais remplacer un
            # arrêt d'urgence demandé entre-temps par Telegram
            self._j("set_state", "engine", json.dumps(self.control))

    def paused_markets(self) -> dict[str, str]:
        """Copie des pauses par marché (lecture depuis un autre fil)."""
        with self._lock:
            return dict(self.paused)

    def request_emergency_stop(self, reason: str = "demande du propriétaire") -> None:
        """/urgence + /confirmer : fermer TOUTES les positions, réessayer à chaque cycle
        jusqu'à ce que tout soit fermé (CDC §6). Les entrées restent ensuite en pause."""
        with self._lock:
            self.control.update(emergency=True, attempts=0, paused=f"arrêt d'urgence ({reason})",
                                paused_origin=rules.URGENCE, proposals=[],
                                autonomous=False)
            self._save_control()
        self.alert("critical", f"ARRÊT D'URGENCE demandé ({reason}) : fermeture de toutes les "
                               "positions")

    def pause_entries(self, reason: str = "demande du propriétaire") -> None:
        """/pause : plus aucune nouvelle entrée ; les positions ouvertes restent gérées."""
        with self._lock:
            self.control["paused"] = reason
            self.control["paused_origin"] = rules.MANUELLE
            self._save_control()
        self.alert("warning", f"Entrées en pause : {reason}")

    def stop_all_entries(self, reason: str = "demande du propriétaire") -> str:
        """/tout_arreter : plus AUCUNE nouvelle entrée, par aucun chemin (signal, bouton autonome,
        proposition validée, ouverture forcée). Propositions en attente annulées, bouton
        autonome coupé. Les positions ouvertes restent gérées (stops, sorties) et RIEN n'est
        fermé : pour fermer, /urgence puis ARRÊT. Levé seulement par /reprendre."""
        with self._lock:
            self.control["paused"] = f"tout arrêter ({reason})"
            self.control["paused_origin"] = rules.MANUELLE
            self.control["halt"] = reason
            self.control["proposals"] = []
            self.control["autonomous"] = False
            self._requests = [r for r in self._requests
                              if r.get("type") not in ("proposition", "ouvrir")]
            self._save_control()
        message = ("TOUT ARRÊTÉ : plus aucune nouvelle entrée (signal, bouton autonome, "
                   "proposition, ouverture forcée) ; propositions annulées, mode autonome coupé. "
                   "Les positions ouvertes restent gérées, rien n'est fermé. Pour tout fermer : "
                   "/urgence. Pour relancer les entrées : /reprendre.")
        self.alert("critical", f"{message} ({reason})")
        return message

    def resume_entries(self) -> None:
        """/reprendre : refusé tant qu'un arrêt d'urgence n'a pas tout fermé."""
        with self._lock:
            refused = self.control["emergency"] or not self._control_loaded
            if not refused:
                self.control["paused"] = ""
                self.control["paused_origin"] = ""
                self.control["halt"] = ""       # /tout_arreter levé par le propriétaire seul
                markets = sorted(self.paused)
                self.paused.clear()             # K8 : /reprendre lève aussi les pauses par marché
                # D2 : ▶ Reprendre lève AUSSI les causes automatiques (règles 1, 2, plancher)
                lifted = sorted({c["origin"] for c in self.control["auto"]})
                self.control["auto"] = []
                self._save_control()
        if refused:
            self.alert("warning", "Reprise refusée : arrêt d'urgence en cours ou état du "
                                  "moteur pas encore relu dans le journal")
            return
        for name in self.brokers:               # plancher et références réarmés
            try:
                self.breakers.rearm(name)
            except JournalUnavailable:
                self.alert("error", f"{name} : disjoncteurs non réarmés (journal indisponible)")
        details = [f"marchés : {', '.join(markets)}"] if markets else []
        if lifted:
            details.append(f"causes levées : {', '.join(lifted)}")
        self.alert("info", "Entrées reprises" + (f" ({' ; '.join(details)})" if details else ""))

    def _emergency_close(self) -> None:
        if not self.control["emergency"]:
            return
        with self._lock:
            self.control["attempts"] += 1
        for row in self._open_rows():
            broker = self.brokers.get(row["platform"])
            if broker is None:
                continue
            try:
                broker.close_position(row["id"])
                self._record_close(row, broker, "arrêt d'urgence")
            except Exception as exc:  # noqa: BLE001
                # nouvel essai au prochain cycle (alerte groupée toutes les N tentatives)
                self.alert("error", f"{row['market']} : fermeture d'urgence impossible ({exc})",
                           key=f"urgence:{row['id']}")
        orphans = [m for name, broker in self.brokers.items()
                   for m in self._close_orphans(name, broker, "arrêt d'urgence")]
        remaining = self._open_rows() + [{"market": m} for m in orphans]
        uncertain = self._j("orders", "uncertain")
        if uncertain is None or uncertain:
            # m1 : un ordre incertain cache peut-être une position : jamais « terminé » avant
            # qu'il soit résolu (recherché à chaque cycle, voir _resolve_uncertain)
            pending = [{"market": o["market"]} for o in uncertain or []]
            remaining = remaining or pending or [{"market": "journal illisible"}]
        if not remaining:
            with self._lock:
                self.control.update(emergency=False, paused="arrêt d'urgence terminé : "
                                    "reprendre manuellement (/reprendre)",
                                    paused_origin=rules.URGENCE)
            self.alert("critical", f"Arrêt d'urgence terminé en {self.control['attempts']} "
                                   "tentative(s) : toutes les positions sont fermées")
        elif self.control["attempts"] % self.settings.engine.emergency_alert_every == 0:
            self.alert("critical", f"Arrêt d'urgence : {len(remaining)} position(s) encore "
                                   f"ouverte(s) après {self.control['attempts']} tentatives "
                                   f"({', '.join(r['market'] for r in remaining)})")
        self._save_control()

    # --- équipe d'analyse (CDC §5) ------------------------------------------------------------

    def _refresh_news(self) -> None:
        if self.news is None:
            return
        try:
            self.news.refresh(background=True)
        except Exception as exc:  # noqa: BLE001
            self.alert("warning", f"veille indisponible : {exc}", key="veille")
            return
        failures = getattr(self.news, "failures", {})
        for source, err in self.news.errors.items():
            # 23 nov. : un échec isolé (connexion instable) n'alerte plus ; la source garde
            # ses dernières nouvelles. Alerte si elle manque ALERT_AFTER_FAILURES fois de suite
            if failures.get(source, ALERT_AFTER_FAILURES) < ALERT_AFTER_FAILURES:
                continue
            self.alert("warning", f"veille : source {source} indisponible ({err}), les autres "
                                  "contrôles s'appliquent", key=f"veille:{source}")

    def _real_risk_pct(self, market, sig, qty: float) -> float:
        equity = self.equity.get(market.platform) or 0.0
        if equity <= 0:
            return self.settings.risk.risk_per_trade_pct
        per_unit = abs(sig.entry - sig.stop) + 2 * self._fee_rate(market.platform) * sig.entry
        return qty * per_unit / equity * 100

    def _advisors_block(self, market, sig, df, candle_ts: int, risk_pct: float) -> bool:
        """Chaîne « 1 refus suffit » ; chaque décision est enregistrée avec sa raison."""
        if not self.analysts:
            return False
        now = self._clock()
        history = self._j("equity_history", market.platform, int(now) - 86_400) or []
        ctx = AdvisorContext(
            symbol=market.symbol, platform=market.platform, strategy=market.strategy,
            side=sig.side, entry=sig.entry, stop=sig.stop, target=sig.target, now=now,
            candles=df, equity=self.equity.get(market.platform, 0.0),
            equity_24h=[e["value"] for e in history], open_rows=self._open_rows(),
            trades=self._j("recent_trades", 50) or [],
            risk_pct=risk_pct)
        verdicts = run_chain(self.analysts, ctx, live=self.settings.mode == "live",
                             shadow=set(self.settings.analysts.shadow))
        for v in verdicts:
            self._j("save_decision", market.symbol, candle_ts,
                    f"{v.advisor} (ombre)" if v.shadow else v.advisor, v.blocked,
                    v.reason or ("refus" if v.blocked else ""))
        # 14 déc. (propriétaire) : l'avis de chaque assistant part sur Telegram
        self._alert_out("info", self._advice_message(market, sig, verdicts, ctx.analyses))
        last = verdicts[-1] if verdicts else None
        if last is not None and last.blocked and not last.shadow:
            self.alert("info", f"{market.symbol} : entrée bloquée par {last.advisor} — "
                               f"{last.reason}")
            return True
        return False

    def _advice_message(self, market, sig, verdicts, figures: dict) -> str:
        side = "achat" if sig.side == "buy" else "vente"
        lines = [f"🧠 {market.symbol} ({side}) — avis des assistants"]
        for n, adv in enumerate(self.analysts or []):
            label = ADVISOR_LABELS.get(adv.name, adv.name)
            if n >= len(verdicts):
                lines.append(f"➖ {label} : non consulté (un refus suffit)")
                continue
            v = verdicts[n]
            reason = safe_title(v.reason) if v.reason else ("refus" if v.blocked else
                                                            "pas d'objection")
            mark = "👁 (ombre, sans blocage)" if v.shadow else "❌" if v.blocked else "✅"
            lines.append(f"{mark} {label} : {reason}")
        shown = [f"{FIGURE_LABELS[k]} {figures[k]}" for k in FIGURE_LABELS
                 if figures.get(k) is not None]
        if shown:
            lines.append("Chiffres : " + " ; ".join(shown))
        return "\n".join(lines)

    # --- lecture publique (tableau de bord, Telegram, rapports) -----------------------------

    def now(self) -> float:
        return self._clock()

    def open_positions(self) -> list[dict]:
        return self._open_rows()

    def status(self) -> str:
        """actif | en pause | arrêt d'urgence | arrêt de sécurité (CDC §7)."""
        if self.control["emergency"]:
            return "arrêt d'urgence"
        if self.control["paused"] or self.paused or not self._control_loaded \
                or self.control["auto"] \
                or any(self.breakers.safety_stopped(p) for p in self.brokers):
            return "en pause"
        return "actif"

    def _fee_rate(self, platform: str) -> float:
        """Frais par côté de la plateforme, lus dans config.yaml (costs)."""
        try:
            return self.settings.costs.of(platform).fee_pct / 100
        except AttributeError:
            return 0.0

    def _save_equity(self, platform: str, value: float) -> None:
        """Capital CONFIRMÉ uniquement (K1) : ce que lisent l'analyste des risques, /pret et la
        courbe du tableau de bord. A7 : au plus un point toutes les equity_save_minutes."""
        now = self._clock()
        last = self._equity_saved.get(platform)
        if last is not None and now - last < self.settings.engine.equity_save_minutes * 60:
            return
        self._equity_saved[platform] = now
        self._j("save_equity", platform, value, int(now))   # horodaté avec l'horloge du moteur
