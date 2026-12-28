"""Journal SQLite (CDC §4, §6, §9).

- Un fichier par mode : data/tradebot_demo.db et data/tradebot_live.db (settings.db_path).
  La base mémorise son mode : ouvrir une base démo en réel (ou l'inverse) est refusé.
- Mode WAL, schéma versionné par migrations (PRAGMA user_version).
- Écritures idempotentes (clés naturelles) : un rejeu ne crée jamais de doublon.
- Disque plein / base illisible : l'écriture est gardée en mémoire, dans l'ordre, et
  JournalUnavailable est levée (l'appelant alerte sur Telegram et continue en mémoire).
  Les écritures en attente sont rejouées, en une seule transaction, dès que la base
  redevient accessible. Une transaction en échec n'écrit rien : jamais de position fantôme.
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

# --- Schéma ---------------------------------------------------------------------------------

MIGRATIONS: list[str] = [
    # v1 : tables de base
    """
    CREATE TABLE candles_seen (
        market TEXT PRIMARY KEY,
        last_close_ts INTEGER NOT NULL
    );
    CREATE TABLE signals (
        market TEXT NOT NULL,
        candle_ts INTEGER NOT NULL,
        strategy TEXT NOT NULL,
        side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
        entry REAL NOT NULL,
        stop REAL NOT NULL,
        target REAL NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        created_ts INTEGER NOT NULL,
        PRIMARY KEY (market, candle_ts)
    );
    CREATE TABLE decisions (
        market TEXT NOT NULL,
        candle_ts INTEGER NOT NULL,
        advisor TEXT NOT NULL,
        blocked INTEGER NOT NULL CHECK (blocked IN (0, 1)),
        reason TEXT NOT NULL DEFAULT '',
        created_ts INTEGER NOT NULL,
        PRIMARY KEY (market, candle_ts, advisor)
    );
    CREATE TABLE orders (
        client_id TEXT PRIMARY KEY,
        platform TEXT NOT NULL,
        market TEXT NOT NULL,
        side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
        qty REAL NOT NULL,
        status TEXT NOT NULL,
        broker_id TEXT,
        payload TEXT NOT NULL DEFAULT '{}',
        created_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL
    );
    CREATE TABLE positions (
        id TEXT PRIMARY KEY,
        platform TEXT NOT NULL,
        market TEXT NOT NULL,
        side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
        qty REAL NOT NULL CHECK (qty > 0),
        entry REAL NOT NULL,
        stop REAL NOT NULL,
        target REAL NOT NULL,
        client_id TEXT NOT NULL,
        strategy TEXT NOT NULL DEFAULT '',
        opened_ts INTEGER NOT NULL,
        closed_ts INTEGER,
        exit_price REAL,
        close_reason TEXT
    );
    CREATE TABLE trades (
        position_id TEXT PRIMARY KEY,
        platform TEXT NOT NULL,
        market TEXT NOT NULL,
        side TEXT NOT NULL,
        qty REAL NOT NULL,
        entry REAL NOT NULL,
        exit REAL NOT NULL,
        pnl REAL NOT NULL,
        fees REAL NOT NULL,
        ts INTEGER NOT NULL
    );
    CREATE TABLE equity (
        ts INTEGER NOT NULL,
        platform TEXT NOT NULL,
        value REAL NOT NULL,
        PRIMARY KEY (ts, platform)
    );
    CREATE TABLE events (
        id TEXT PRIMARY KEY,
        ts INTEGER NOT NULL,
        level TEXT NOT NULL,
        message TEXT NOT NULL
    );
    """,
    # v2 : mode de la base (démo / réel) et index de lecture
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE INDEX idx_positions_open ON positions (closed_ts);
    CREATE INDEX idx_orders_status ON orders (status);
    CREATE INDEX idx_trades_ts ON trades (ts);
    CREATE INDEX idx_events_ts ON events (ts);
    CREATE INDEX idx_equity_platform ON equity (platform, ts);
    """,
    # v3 : avoirs présents au premier démarrage (personnels, ignorés) et référence du stop
    #      posé chez la plateforme (OCO Binance) pour reprendre la protection au redémarrage
    """
    CREATE TABLE baseline (
        asset TEXT PRIMARY KEY,
        amount REAL NOT NULL CHECK (amount >= 0)
    );
    ALTER TABLE positions ADD COLUMN protection_ref TEXT NOT NULL DEFAULT '';
    """,
    # v4 : stop, objectif et stratégie du signal d'origine enregistrés avec l'ordre AVANT
    #      l'envoi, pour protéger un ordre incertain retrouvé exécuté plus tard
    """
    ALTER TABLE orders ADD COLUMN stop REAL;
    ALTER TABLE orders ADD COLUMN target REAL;
    ALTER TABLE orders ADD COLUMN strategy TEXT NOT NULL DEFAULT '';
    """,
    # v5 : résultat de chaque trade en multiples de R (CDC V3 §8)
    """
    CREATE TABLE trade_stats (
        position_id TEXT PRIMARY KEY,
        market TEXT NOT NULL,
        strategy TEXT NOT NULL,
        risk REAL NOT NULL,
        r_multiple REAL NOT NULL,
        mae_r REAL NOT NULL,
        mfe_r REAL NOT NULL,
        slippage_r REAL,
        ts INTEGER NOT NULL
    );
    """,
]
SCHEMA_VERSION = len(MIGRATIONS)

MAX_REJECTED = 100                  # n9 : écritures refusées gardées pour l'examen
ORDER_STATUSES = frozenset({"pending", "uncertain", "filled", "rejected", "cancelled"})
EVENT_LEVELS = frozenset({"info", "warning", "error", "critical"})
MAX_PENDING = 50_000   # au-delà, seules les écritures secondaires sont abandonnées


# --- Erreurs --------------------------------------------------------------------------------

class JournalError(Exception):
    """Erreur bloquante : le robot ne doit pas démarrer avec ce journal."""


class JournalUnavailable(Exception):
    """Base inaccessible : l'écriture est gardée en mémoire et sera rejouée."""

    def __init__(self, cause: str, pending: int) -> None:
        super().__init__(f"journal indisponible ({cause}) — {pending} écriture(s) en attente")
        self.cause = cause
        self.pending = pending


@dataclass(frozen=True)
class _Op:
    sql: str
    params: tuple
    critical: bool   # ordres, positions, trades, signaux, décisions : jamais abandonnés


# --- Journal --------------------------------------------------------------------------------

class Journal:
    def __init__(self, path: str | Path, mode: str, clock: Callable[[], float] = time.time,
                 on_alert: Callable[[str, str], None] | None = None):
        if mode not in ("demo", "live"):
            raise JournalError(f"mode inconnu : {mode}")
        self.path = Path(path)
        self.mode = mode
        self._clock = clock
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._pending: list[_Op] = []
        self.dropped = 0                 # écritures secondaires abandonnées (file pleine)
        self.rejected: list[_Op] = []    # écritures refusées par le schéma
        self._on_alert = on_alert
        try:
            self._ensure_connection()
        except JournalUnavailable as exc:
            # démarrage en mémoire : la base sera rattrapée plus tard, mais on alerte AUSSITÔT
            self._report("critical", f"journal {self.path.name} indisponible au démarrage : "
                                     f"{exc.cause}")

    def _report(self, level: str, message: str) -> None:
        """Erreur du journal : toujours journalisée (logging) et alertée si possible."""
        log = logging.getLogger("tradebot.journal")
        log.log(logging.CRITICAL if level == "critical" else logging.ERROR, message)
        if self._on_alert is not None:
            try:
                self._on_alert(level, message)
            # une alerte ne doit jamais casser le journal
            except Exception:
                log.exception("alerte du journal impossible")

    @classmethod
    def from_settings(cls, settings, **kw) -> Journal:
        return cls(settings.db_path, settings.mode, **kw)

    # -- connexion et migrations -------------------------------------------------------------

    def _ensure_connection(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=5, isolation_level=None,
                                   check_same_thread=False)
            try:
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("PRAGMA foreign_keys=ON")
                self._migrate(conn)
                self._check_mode(conn)
            except BaseException:
                conn.close()
                raise
        except (sqlite3.Error, OSError) as exc:
            raise JournalUnavailable(str(exc), len(self._pending)) from None
        self._conn = conn
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise JournalError(f"schéma du journal v{version} plus récent que le robot "
                               f"(v{SCHEMA_VERSION}) : mettre le robot à jour")
        for target in range(version + 1, SCHEMA_VERSION + 1):
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in MIGRATIONS[target - 1].split(";"):
                    if statement.strip():
                        conn.execute(statement)
                conn.execute(f"PRAGMA user_version={target}")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def _check_mode(self, conn: sqlite3.Connection) -> None:
        row = conn.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
        if row is None:
            conn.execute("INSERT INTO meta (key, value) VALUES ('mode', ?)", (self.mode,))
        elif row[0] != self.mode:
            raise JournalError(f"{self.path.name} est un journal {row[0]!r}, "
                               f"refusé en mode {self.mode!r} (journaux démo et réel séparés)")

    def _drop_connection(self) -> None:
        if self._conn is not None:
            with suppress(sqlite3.Error):       # base peut-être déjà corrompue
                self._conn.close()
            self._conn = None

    def close(self) -> None:
        with self._lock:
            self._drop_connection()

    # -- écriture avec mise en attente -------------------------------------------------------

    @property
    def pending(self) -> int:
        return len(self._pending)

    @property
    def available(self) -> bool:
        return self._conn is not None and not self._pending

    def _apply(self, conn: sqlite3.Connection, ops: list[_Op]) -> list[_Op]:
        """Applique les écritures en UNE transaction : tout ou rien en cas de panne.
        Une écriture refusée par le schéma (contrainte) est écartée seule, pour ne jamais
        bloquer la file d'attente ; elle est renvoyée à l'appelant."""
        rejected: list[_Op] = []
        conn.execute("BEGIN IMMEDIATE")
        try:
            for op in ops:
                conn.execute("SAVEPOINT op")
                try:
                    conn.execute(op.sql, op.params)
                except sqlite3.IntegrityError:
                    conn.execute("ROLLBACK TO op")
                    rejected.append(op)
                conn.execute("RELEASE op")
            conn.execute("COMMIT")
            return rejected
        except BaseException:
            with suppress(sqlite3.Error):       # transaction déjà annulée par SQLite
                conn.execute("ROLLBACK")
            raise

    def _queue(self, ops: list[_Op]) -> None:
        self._pending.extend(ops)
        if len(self._pending) > MAX_PENDING:
            excess = len(self._pending) - MAX_PENDING
            kept: list[_Op] = []
            for op in self._pending:
                if excess and not op.critical:
                    excess -= 1
                    self.dropped += 1
                    continue
                kept.append(op)
            self._pending = kept

    def _write(self, *ops: _Op) -> None:
        with self._lock:
            batch = [*self._pending, *ops]
            try:
                conn = self._ensure_connection()
                rejected = self._apply(conn, batch)
            except JournalUnavailable as exc:
                self._queue(list(ops))
                raise JournalUnavailable(exc.cause, len(self._pending)) from None
            except (sqlite3.Error, OSError) as exc:
                self._drop_connection()   # base peut-être corrompue : on rouvrira
                self._queue(list(ops))
                raise JournalUnavailable(str(exc), len(self._pending)) from None
            self._pending.clear()
            self.rejected.extend(rejected)
            del self.rejected[:-MAX_REJECTED]     # n9 : liste bornée (les plus récentes)
            for op in rejected:
                self._report("error", "écriture refusée par le schéma du journal : "
                                      f"{op.sql.split('(')[0].strip()}")
            if any(op in rejected for op in ops):
                raise ValueError("écriture refusée par le schéma du journal")

    def flush(self) -> bool:
        """Rejoue les écritures en attente. True si tout est écrit."""
        with self._lock:
            if not self._pending:
                try:
                    self._ensure_connection()
                except JournalUnavailable:
                    return False
                return True
            try:
                self._write()
            except JournalUnavailable:
                return False
            return True

    def _now(self) -> int:
        return int(self._clock())

    # -- bougies (CDC §3 : une décision par bougie clôturée) ---------------------------------

    def mark_candle_seen(self, market: str, close_ts: int) -> None:
        self._write(_Op(
            "INSERT INTO candles_seen (market, last_close_ts) VALUES (?, ?) "
            "ON CONFLICT(market) DO UPDATE SET "
            "last_close_ts = MAX(last_close_ts, excluded.last_close_ts)",
            (market, int(close_ts)), critical=False))

    def last_candle_seen(self, market: str) -> int | None:
        row = self._read("SELECT last_close_ts FROM candles_seen WHERE market=?", (market,))
        return row[0]["last_close_ts"] if row else None

    # -- signaux et décisions des conseillers (CDC §5) ---------------------------------------

    def save_signal(self, market: str, candle_ts: int, strategy: str, side: str,
                    entry: float, stop: float, target: float, reason: str = "") -> None:
        _check_side(side)
        _check_finite(entry=entry, stop=stop, target=target)
        self._write(_Op(
            "INSERT INTO signals (market, candle_ts, strategy, side, entry, stop, target, "
            "reason, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(market, candle_ts) DO NOTHING",
            (market, int(candle_ts), strategy, side, entry, stop, target, reason, self._now()),
            critical=True))

    def save_decision(self, market: str, candle_ts: int, advisor: str, blocked: bool,
                      reason: str = "") -> None:
        if blocked and not reason:
            raise ValueError("un blocage doit avoir une raison")
        self._write(_Op(
            "INSERT INTO decisions (market, candle_ts, advisor, blocked, reason, created_ts) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(market, candle_ts, advisor) DO UPDATE SET "
            "blocked=excluded.blocked, reason=excluded.reason",
            (market, int(candle_ts), advisor, int(bool(blocked)), reason, self._now()),
            critical=True))

    # -- ordres (CDC §6 : un ordre incertain n'est jamais renvoyé) ---------------------------

    def save_order(self, client_id: str, platform: str, market: str, side: str, qty: float,
                   status: str, broker_id: str | None = None,
                   payload: dict | None = None, stop: float | None = None,
                   target: float | None = None, strategy: str = "") -> None:
        _check_side(side)
        if status not in ORDER_STATUSES:
            raise ValueError(f"statut d'ordre inconnu : {status}")
        _check_finite(qty=qty)
        if stop is not None or target is not None:
            _check_finite(stop=stop, target=target)
        now = self._now()
        self._write(_Op(
            "INSERT INTO orders (client_id, platform, market, side, qty, status, broker_id, "
            "payload, created_ts, updated_ts, stop, target, strategy) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(client_id) DO UPDATE SET status=excluded.status, "
            "broker_id=COALESCE(excluded.broker_id, orders.broker_id), "
            "payload=excluded.payload, updated_ts=excluded.updated_ts, "
            "stop=COALESCE(excluded.stop, orders.stop), "
            "target=COALESCE(excluded.target, orders.target), "
            "strategy=CASE WHEN excluded.strategy != '' THEN excluded.strategy "
            "ELSE orders.strategy END",
            (client_id, platform, market, side, qty, status, broker_id,
             json.dumps(payload or {}, sort_keys=True), now, now, stop, target, strategy),
            critical=True))

    def orders(self, status: str | None = None) -> list[dict]:
        if status is None:
            return self._read("SELECT * FROM orders ORDER BY created_ts")
        return self._read("SELECT * FROM orders WHERE status=? ORDER BY created_ts", (status,))

    # -- positions et trades -----------------------------------------------------------------

    def open_position(self, position_id: str, platform: str, market: str, side: str,
                      qty: float, entry: float, stop: float, target: float, client_id: str,
                      strategy: str = "") -> None:
        _check_side(side)
        _check_finite(qty=qty, entry=entry, stop=stop, target=target)
        if qty <= 0:
            raise ValueError("quantité nulle ou négative")
        if (side == "buy" and stop >= entry) or (side == "sell" and stop <= entry):
            raise ValueError("stop du mauvais côté de l'entrée")
        self._write(_Op(
            "INSERT INTO positions (id, platform, market, side, qty, entry, stop, target, "
            "client_id, strategy, opened_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO NOTHING",
            (position_id, platform, market, side, qty, entry, stop, target, client_id,
             strategy, self._now()),
            critical=True))

    def update_stop(self, position_id: str, stop: float) -> None:
        _check_finite(stop=stop)
        self._write(_Op("UPDATE positions SET stop=? WHERE id=? AND closed_ts IS NULL",
                        (stop, position_id), critical=True))

    def close_position(self, position_id: str, exit_price: float, reason: str) -> None:
        _check_finite(exit_price=exit_price)
        self._write(_Op(
            "UPDATE positions SET closed_ts=?, exit_price=?, close_reason=? "
            "WHERE id=? AND closed_ts IS NULL",
            (self._now(), exit_price, reason, position_id), critical=True))

    def save_trade(self, position_id: str, platform: str, market: str, side: str, qty: float,
                   entry: float, exit_price: float, pnl: float, fees: float) -> None:
        _check_side(side)
        _check_finite(qty=qty, entry=entry, exit_price=exit_price, pnl=pnl, fees=fees)
        self._write(_Op(
            "INSERT INTO trades (position_id, platform, market, side, qty, entry, exit, pnl, "
            "fees, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(position_id) DO NOTHING",
            (position_id, platform, market, side, qty, entry, exit_price, pnl, fees,
             self._now()),
            critical=True))

    def save_trade_stats(self, position_id: str, market: str, strategy: str, risk: float,
                         r_multiple: float, mae_r: float, mfe_r: float,
                         slippage_r: float | None) -> None:
        _check_finite(risk=risk, r_multiple=r_multiple, mae_r=mae_r, mfe_r=mfe_r)
        if slippage_r is not None:              # prix attendu inconnu : glissement non mesuré
            _check_finite(slippage_r=slippage_r)
        self._write(_Op(
            "INSERT INTO trade_stats (position_id, market, strategy, risk, r_multiple, mae_r, "
            "mfe_r, slippage_r, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(position_id) DO NOTHING",
            (position_id, market, strategy, risk, r_multiple, mae_r, mfe_r, slippage_r,
             self._now()),
            critical=True))

    def blocked_counts(self, since_ts: float) -> dict[str, int]:
        rows = self._read("SELECT advisor, COUNT(*) AS n FROM decisions WHERE blocked=1 AND "
                          "created_ts >= ? GROUP BY advisor", (int(since_ts),))
        return {r["advisor"]: r["n"] for r in rows}

    def trade_stats(self) -> list[dict]:
        """Du plus ancien au plus récent."""
        return self._read("SELECT * FROM trade_stats ORDER BY ts, rowid")

    def set_protection(self, position_id: str, ref: str) -> None:
        """Référence du stop chez la plateforme (ex. listClientOrderId de l'OCO)."""
        self._write(_Op("UPDATE positions SET protection_ref=? WHERE id=?",
                        (ref, position_id), critical=True))

    # -- lectures pour les rapports, le tableau de bord et /pret (CDC §7, §10) ---------------

    def trades_since(self, ts: float) -> list[dict]:
        """Trades clôturés depuis `ts`, avec la stratégie de la position (récents d'abord)."""
        return self._read("SELECT t.*, COALESCE(p.strategy, '') AS strategy, "
                          "COALESCE(p.close_reason, '') AS close_reason FROM trades t "
                          "LEFT JOIN positions p ON p.id = t.position_id WHERE t.ts >= ? "
                          "ORDER BY t.ts DESC, t.rowid DESC", (int(ts),))

    def events_since(self, ts: float) -> list[dict]:
        return self._read("SELECT ts, level, message FROM events WHERE ts >= ? ORDER BY ts",
                          (int(ts),))

    def equity_points(self, since_ts: float) -> list[dict]:
        """Toutes plateformes : (ts, platform, value), dans l'ordre chronologique."""
        return self._read("SELECT ts, platform, value FROM equity WHERE ts >= ? ORDER BY ts",
                          (int(since_ts),))

    def first_activity_ts(self) -> float | None:
        rows = self._read("SELECT MIN(ts) AS t FROM equity")
        return rows[0]["t"] if rows and rows[0]["t"] is not None else None

    def last_trade_activity_ts(self) -> float | None:
        """Dernière position ouverte ou fermée (alerte « aucun trade depuis N jours »)."""
        rows = self._read("SELECT MAX(t) AS t FROM (SELECT MAX(opened_ts) AS t FROM positions "
                          "UNION ALL SELECT MAX(ts) AS t FROM trades)")
        return rows[0]["t"] if rows and rows[0]["t"] is not None else None

    def blocked_signals(self, since_ts: float) -> list[dict]:
        """Entrées bloquées par un conseiller, avec leur signal (superviseur, CDC §5)."""
        return self._read("SELECT d.advisor, d.reason AS block_reason, s.* FROM decisions d "
                          "JOIN signals s ON s.market = d.market AND s.candle_ts = d.candle_ts "
                          "WHERE d.blocked = 1 AND s.candle_ts >= ? ORDER BY s.candle_ts",
                          (int(since_ts),))

    def recent_decisions(self, market: str, limit: int = 5) -> list[dict]:
        """Dernières décisions du robot sur un marché (analyse des alertes, D2)."""
        return self._read("SELECT advisor, blocked, reason, candle_ts FROM decisions "
                          "WHERE market=? ORDER BY created_ts DESC, rowid DESC LIMIT ?",
                          (market, int(limit)))

    def refusals_since(self, ts: float) -> list[dict]:
        """Refus du robot depuis `ts` (tableau de bord : « pourquoi le robot ne trade pas »)."""
        return self._read("SELECT market, advisor, reason, created_ts FROM decisions "
                          "WHERE blocked=1 AND created_ts >= ? ORDER BY created_ts DESC", (int(ts),))

    def signals_since(self, ts: float) -> int:
        return int(self._read("SELECT count(*) AS n FROM signals WHERE created_ts >= ?",
                              (int(ts),))[0]["n"])

    def trades_totals(self) -> tuple[int, float]:
        """Nombre de trades fermés et gain net total depuis le début de ce journal."""
        row = self._read("SELECT count(*) AS n, COALESCE(SUM(pnl), 0) AS pnl FROM trades")[0]
        return int(row["n"]), float(row["pnl"])

    def decisions_for(self, market: str, candle_ts: int) -> list[dict]:
        """Avis des conseillers sur une bougie (analyse des pertes)."""
        return self._read("SELECT advisor, blocked, reason FROM decisions WHERE market=? AND "
                          "candle_ts=? ORDER BY created_ts, rowid", (market, int(candle_ts)))

    def states_with_prefix(self, prefix: str) -> list[str]:
        """Valeurs des états dont la clé commence par `prefix` (analyses de pertes)."""
        esc = prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        rows = self._read("SELECT value FROM meta WHERE key LIKE ? ESCAPE '!'",
                          (f"state:{esc}%",))
        return [r["value"] for r in rows]

    def filled_orders_without_position(self) -> list[dict]:
        """Cohérence du journal (/pret) : tout ordre exécuté doit avoir sa position."""
        return self._read("SELECT * FROM orders o WHERE o.status = 'filled' AND NOT EXISTS "
                          "(SELECT 1 FROM positions p WHERE p.client_id = o.client_id)")

    def count_opened_since(self, ts: int) -> int:
        """Nombre de positions ouvertes depuis `ts` (toutes plateformes) : 10 trades/jour."""
        rows = self._read("SELECT COUNT(*) AS n FROM positions WHERE opened_ts >= ?", (int(ts),))
        return int(rows[0]["n"])

    # -- état persistant (disjoncteurs : arrêt de sécurité, plus haut, début de journée) ----

    def get_state(self, key: str) -> str | None:
        rows = self._read("SELECT value FROM meta WHERE key=?", (f"state:{key}",))
        return rows[0]["value"] if rows else None

    def set_state(self, key: str, value: str) -> None:
        self._write(_Op("INSERT INTO meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (f"state:{key}", value), critical=True))

    def open_positions(self) -> list[dict]:
        return self._read("SELECT * FROM positions WHERE closed_ts IS NULL ORDER BY opened_ts")

    def position(self, position_id: str) -> dict | None:
        rows = self._read("SELECT * FROM positions WHERE id=?", (position_id,))
        return rows[0] if rows else None

    def recent_trades(self, limit: int = 50) -> list[dict]:
        return self._read("SELECT * FROM trades ORDER BY ts DESC, rowid DESC LIMIT ?", (limit,))

    # -- avoirs de départ (CDC §6 : avoirs personnels ignorés) -------------------------------

    def baseline(self) -> dict[str, float] | None:
        """Avoirs relevés au premier démarrage de ce mode, ou None s'ils ne l'ont jamais été."""
        if not self._read("SELECT value FROM meta WHERE key='baseline_ts'"):
            return None
        return {r["asset"]: r["amount"] for r in self._read("SELECT asset, amount FROM baseline")}

    def save_baseline(self, amounts: dict[str, float]) -> None:
        """Enregistre les avoirs de départ UNE SEULE FOIS : un second appel est sans effet."""
        for asset, amount in amounts.items():
            _check_finite(**{asset: amount})
        ops = [_Op("INSERT INTO baseline (asset, amount) SELECT ?, ? "
                   "WHERE NOT EXISTS (SELECT 1 FROM meta WHERE key='baseline_ts') "
                   "ON CONFLICT(asset) DO NOTHING",
                   (asset, float(amount)), critical=True)
               for asset, amount in sorted(amounts.items())]
        ops.append(_Op("INSERT INTO meta (key, value) VALUES ('baseline_ts', ?) "
                       "ON CONFLICT(key) DO NOTHING", (str(self._now()),), critical=True))
        self._write(*ops)

    # -- capital et événements ---------------------------------------------------------------

    def save_equity(self, platform: str, value: float, ts: int | None = None) -> None:
        _check_finite(value=value)
        self._write(_Op(
            "INSERT INTO equity (ts, platform, value) VALUES (?, ?, ?) "
            "ON CONFLICT(ts, platform) DO UPDATE SET value=excluded.value",
            (self._now() if ts is None else int(ts), platform, value), critical=False))

    def first_equity(self, platform: str) -> float | None:
        """Premier capital enregistré de la plateforme (point de départ affiché au tableau de
        bord, demande du propriétaire du 30 nov.)."""
        rows = self._read("SELECT value FROM equity WHERE platform=? ORDER BY ts LIMIT 1",
                          (platform,))
        return float(rows[0]["value"]) if rows else None

    def equity_history(self, platform: str, since_ts: int = 0) -> list[dict]:
        return self._read("SELECT ts, value FROM equity WHERE platform=? AND ts>=? ORDER BY ts",
                          (platform, since_ts))

    def log_event(self, level: str, message: str) -> None:
        if level not in EVENT_LEVELS:
            raise ValueError(f"niveau inconnu : {level}")
        self._write(_Op("INSERT INTO events (id, ts, level, message) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(id) DO NOTHING",
                        (uuid.uuid4().hex, self._now(), level, message), critical=False))

    def events(self, limit: int = 100) -> list[dict]:
        return self._read("SELECT ts, level, message FROM events ORDER BY ts DESC, rowid DESC "
                          "LIMIT ?", (limit,))

    # -- lecture -----------------------------------------------------------------------------

    def _read(self, sql: str, params: tuple = ()) -> list[dict]:
        """Lecture. Si des écritures sont en attente, on les rejoue d'abord pour ne jamais
        lire un état incomplet ; sinon JournalUnavailable."""
        with self._lock:
            if self._pending and not self.flush():
                raise JournalUnavailable("écritures en attente non rejouées", self.pending)
            try:
                conn = self._ensure_connection()
                cur = conn.execute(sql, params)
                cols = [c[0] for c in cur.description]
                return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
            except (sqlite3.Error, OSError) as exc:
                self._drop_connection()
                raise JournalUnavailable(str(exc), len(self._pending)) from None


def _check_side(side: str) -> None:
    if side not in ("buy", "sell"):
        raise ValueError(f"sens inconnu : {side}")


def _check_finite(**values: float | None) -> None:
    for name, v in values.items():
        if v is None or not math.isfinite(v):
            raise ValueError(f"{name} invalide : {v}")
