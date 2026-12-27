"""Chargement et validation stricte de config/config.yaml et du .env (CDC §3, §4 et §8).

Chaque section est un modèle strict : une valeur absurde, une faute de frappe, un texte à la
place d'un nombre ou un paramètre inconnu bloque le démarrage avec un message en français.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class ConfigError(Exception):
    pass


class Strict(BaseModel):
    # strict : "10" n'est pas un nombre, "yes" n'est pas un booléen (CDC §4) ;
    # un entier reste accepté là où un décimal est attendu (1 pour 1.0)
    # allow_inf_nan=False (ADV2) : « .nan » ou « .inf » refusés, sinon les bornes ge/le ne
    # protègent rien et les disjoncteurs ne se déclencheraient jamais (x >= nan est faux)
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
WEEKDAY_HHMM = r"^(mon|tue|wed|thu|fri|sat|sun) ([01]\d|2[0-3]):[0-5]\d$"
HTTPS_URL = r"^https://[A-Za-z0-9.-]+(:\d+)?(/\S*)?$"
# bougies chargées par le moteur à chaque décision (ADV3 : aucun indicateur plus long)
CANDLES_FETCHED = 300
INDICATOR_MARGIN = 20
DEMO_HOST_MARKERS = ("demo", "testnet")


def _host(url: str) -> str:
    return url.split("//", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()


def _check_demo_live(demo: str, live: str, name: str) -> None:
    """ADV1 : l'URL démo ne doit jamais pointer vers la vraie plateforme."""
    d, l_ = _host(demo), _host(live)
    if d == l_:
        raise ValueError(f"{name} : URL démo identique à l'URL réelle ({d})")
    if not any(m in d for m in DEMO_HOST_MARKERS):
        raise ValueError(f"{name} : l'URL démo ({d}) doit être un hôte de démo/testnet")
    if any(m in l_ for m in DEMO_HOST_MARKERS):
        raise ValueError(f"{name} : l'URL réelle ({l_}) pointe vers la démo")


# --- Marchés --------------------------------------------------------------------------------

class Market(Strict):
    platform: Literal["binance", "capital"]
    symbol: str = Field(pattern=r"^[A-Z0-9]{3,20}$")
    strategy: Literal["trend_ema", "mean_reversion", "breakout"]
    sides: list[Literal["buy", "sell"]] = Field(min_length=1, max_length=2)
    enabled: bool = True

    @model_validator(mode="after")
    def _no_short_on_spot(self) -> Market:
        if self.platform == "binance" and "sell" in self.sides:
            raise ValueError(f"{self.symbol} : aucune vente à découvert sur Binance spot")
        if len(set(self.sides)) != len(self.sides):
            raise ValueError(f"{self.symbol} : sens en double")
        return self


# --- Plateformes ----------------------------------------------------------------------------

class BinanceCfg(Strict):
    enabled: bool
    trading_url_demo: str = Field(pattern=HTTPS_URL)
    trading_url_live: str = Field(pattern=HTTPS_URL)
    market_data_url: str = Field(pattern=HTTPS_URL)
    stop_limit_offset_pct: float = Field(ge=0.05, le=5)

    @model_validator(mode="after")
    def _demo_is_demo(self) -> BinanceCfg:
        _check_demo_live(self.trading_url_demo, self.trading_url_live, "binance")
        return self


class CapitalCfg(Strict):
    enabled: bool
    url_demo: str = Field(pattern=HTTPS_URL)
    url_live: str = Field(pattern=HTTPS_URL)
    keepalive_minutes: int = Field(ge=1, le=9)   # la session Capital.com expire après 10 min

    @model_validator(mode="after")
    def _demo_is_demo(self) -> CapitalCfg:
        _check_demo_live(self.url_demo, self.url_live, "capital")
        return self


class Platforms(Strict):
    binance: BinanceCfg
    capital: CapitalCfg


# --- Stratégies (CDC §3) --------------------------------------------------------------------

class TrendEmaCfg(Strict):
    ema_fast: int = Field(ge=2, le=200)
    ema_slow: int = Field(ge=3, le=400)
    ema_filter: int = Field(ge=10, le=500)
    adx_min: float = Field(ge=0, le=100)
    stop_atr: float = Field(gt=0, le=10)
    target_atr: float = Field(gt=0, le=20)

    @model_validator(mode="after")
    def _order(self) -> TrendEmaCfg:
        if not self.ema_fast < self.ema_slow < self.ema_filter:
            raise ValueError("il faut ema_fast < ema_slow < ema_filter")
        return self


class MeanReversionCfg(Strict):
    rsi_period: int = Field(ge=2, le=100)
    rsi_entry: float = Field(gt=0, lt=50)
    rsi_exit: float = Field(gt=0, lt=100)
    bb_period: int = Field(ge=2, le=200)
    bb_std: float = Field(ge=0.5, le=5)
    adx_max: float = Field(ge=0, le=100)
    stop_atr: float = Field(gt=0, le=10)

    @model_validator(mode="after")
    def _order(self) -> MeanReversionCfg:
        if self.rsi_exit <= self.rsi_entry:
            raise ValueError("il faut rsi_exit > rsi_entry")
        return self


class BreakoutCfg(Strict):
    lookback: int = Field(ge=2, le=500)
    atr_ratio_min: float = Field(ge=0, le=5)
    atr_mean_period: int = Field(ge=2, le=500)
    stop_atr: float = Field(gt=0, le=10)
    target_atr: float = Field(gt=0, le=20)
    exit_lookback: int = Field(ge=2, le=500)


class Strategies(Strict):
    trend_ema: TrendEmaCfg
    mean_reversion: MeanReversionCfg
    breakout: BreakoutCfg
    atr_period: int = Field(ge=2, le=100)

    @model_validator(mode="after")
    def _fits_in_loaded_candles(self) -> Strategies:
        """ADV3 : un indicateur plus long que les bougies chargées resterait NaN et le marché
        ne traderait jamais, sans alerte."""
        limit = CANDLES_FETCHED - INDICATOR_MARGIN
        periods = {"trend_ema.ema_filter": self.trend_ema.ema_filter,
                   "trend_ema.ema_slow": self.trend_ema.ema_slow,
                   "mean_reversion.bb_period": self.mean_reversion.bb_period,
                   "mean_reversion.rsi_period": self.mean_reversion.rsi_period,
                   "breakout.lookback": self.breakout.lookback,
                   "breakout.atr_mean_period": self.breakout.atr_mean_period,
                   "breakout.exit_lookback": self.breakout.exit_lookback,
                   "atr_period": self.atr_period}
        too_long = [f"{k}={v}" for k, v in periods.items() if v > limit]
        if too_long:
            raise ValueError(f"période(s) supérieure(s) à {limit} bougies (le moteur en charge "
                             f"{CANDLES_FETCHED}) : {', '.join(too_long)}")
        return self

    def params(self, name: str) -> dict:
        """Paramètres d'une stratégie sous forme de dictionnaire (lecture seule)."""
        return getattr(self, name).model_dump()


# --- Risque (CDC §4) ------------------------------------------------------------------------

class TrailingStopCfg(Strict):
    """Stop suiveur (P2 du CDC) : actif après `activate_r` R de gain, puis suit le meilleur prix
    à `trail_r` R ; ne recule jamais. R = distance initiale entre l'entrée et le stop."""
    enabled: bool
    activate_r: float = Field(ge=0.5, le=5)
    trail_r: float = Field(ge=0.25, le=5)
    # CDC §11 : « protéger les gains de la cassure et de la tendance » (pas du retour à la
    # moyenne, dont l'objectif est proche : mesuré le 18 nov., le stop suiveur y coupe les gains)
    strategies: list[Literal["trend_ema", "mean_reversion", "breakout"]] = Field(min_length=1)


class RulesCfg(Strict):
    """Règles automatiques de pause (décision D2 du propriétaire, 30 nov.). Elles n'utilisent
    QUE la pause des entrées : jamais de fermeture, jamais d'arrêt d'urgence."""
    # plancher : baisse depuis le plus haut -> pause « plancher » sans reprise automatique
    floor_pct: float = Field(ge=2, le=90)
    # test « baisse arrêtée » (règles 1 et 2), sur bougies 1 h du marché
    recovery_lookback_candles: int = Field(ge=2, le=200)   # aucun nouveau plus bas sur N
    recovery_ma_period: int = Field(ge=3, le=400)          # prix au-dessus de cette moyenne
    recovery_slope_candles: int = Field(ge=1, le=50)       # … qui ne descend plus
    # règle 2 : jours de baisse d'affilée (clôtures journalières)
    down_days: int = Field(ge=2, le=15)
    down_days_scope: Literal["actif", "compte", "les_deux"]
    down_days_pause_hours: float = Field(ge=1, le=168)
    timezone: Literal["Africa/Abidjan", "UTC"]              # Abidjan = UTC+0 toute l'année
    # règle 3 : hausse -> suggestions (jamais exécutées sans validation)
    gain_pct: float = Field(ge=1, le=500)
    gain_scope: Literal["position", "solde", "les_deux"]
    # anti-répétition des alertes d'un même type sur une même cible
    alert_min_interval_minutes: int = Field(ge=1, le=1440)


class Risk(Strict):
    risk_per_trade_pct: float = Field(ge=0.01, le=5)
    max_position_pct: float = Field(gt=0, le=100)
    small_account_max_risk_pct: float = Field(ge=0.01, le=5)
    max_spread_to_stop: float = Field(gt=0, le=1)
    daily_loss_pct: float = Field(ge=0.5, le=20)
    suspend_drawdown_r: float = Field(default=10.0, ge=2, le=50)   # suspension d'une stratégie
    weekly_loss_pct: float = Field(default=6.0, ge=0.5, le=30)   # CDC V3 §5
    # CDC V3 §5 : [baisse depuis le plus haut en %, multiplicateur de taille] ; vide = 1
    drawdown_scaling: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(
        default_factory=list, max_length=5)
    max_drawdown_pct: float = Field(ge=1, le=50)
    max_open_positions: int = Field(ge=1, le=20)
    max_forex_positions: int = Field(ge=1, le=10)
    max_trades_per_day: int = Field(ge=1, le=100)
    equity_drop_confirm_pct: float = Field(ge=1, le=50)
    trailing_stop: TrailingStopCfg
    rules: RulesCfg

    @model_validator(mode="after")
    def _coherence(self) -> Risk:
        if self.rules.floor_pct <= self.max_drawdown_pct:
            raise ValueError("rules.floor_pct (plancher) doit être > max_drawdown_pct (règle 1)")
        if self.small_account_max_risk_pct < self.risk_per_trade_pct:
            raise ValueError("small_account_max_risk_pct doit être ≥ risk_per_trade_pct")
        if self.max_forex_positions > self.max_open_positions:
            raise ValueError("max_forex_positions doit être ≤ max_open_positions")
        return self


# --- Analystes (CDC §5) ---------------------------------------------------------------------

class NewsWatchCfg(Strict):
    event_window_min: int = Field(ge=0, le=240)
    high_impact_news_hours: float = Field(ge=0, le=48)
    shock_candle_atr: float = Field(ge=0.5, le=20)
    feed_max_bytes: int = Field(ge=1024, le=2 * 1024 * 1024)   # CDC §8 : 2 Mo maximum
    feed_timeout_s: float = Field(gt=0, le=20)                  # CDC §8 : 20 s maximum
    feeds: list[str] = Field(min_length=1, max_length=30)
    calendar_url: str = Field(pattern=HTTPS_URL)            # A9 : flux JSON public
    refresh_minutes: int = Field(ge=1, le=1440)
    telegram_all_news: bool = False
    headlines_shadow: bool = False          # CDC V3 §6 : titres mesurés sans bloquer
    telegram_every_minutes: int = Field(default=15, ge=1, le=60)
    announcement_impacts: list[Literal["High", "Medium", "Low"]] = Field(min_length=1)
    high_impact_keywords: list[Annotated[str, Field(min_length=3)]] = Field(min_length=1,
                                                                       max_length=200)
    # A9 : devises dont les annonces bloquent les cryptos (et l'or), ex. [USD] ou [USD, EUR]
    crypto_announcement_currencies: list[str] = Field(min_length=1, max_length=10)

    @field_validator("feeds")
    @classmethod
    def _https(cls, v: list[str]) -> list[str]:
        for url in v:
            if not re.match(HTTPS_URL, url):
                raise ValueError(f"flux non HTTPS ou invalide : {url}")
        return v


class FinancialCfg(Strict):
    resistance_atr: float = Field(ge=0, le=5)
    volatility_percentile_max: float = Field(ge=50, le=100)
    min_reward_risk: float = Field(ge=0.5, le=10)
    min_reward_risk_mean_reversion: float = Field(ge=0.5, le=10)
    trend_timeframe_hours: int = Field(ge=2, le=24)          # A6 : tendance de fond en 4 h
    trend_ema: int = Field(ge=5, le=400)
    resistance_lookback: int = Field(ge=5, le=500)


class RiskAnalystCfg(Strict):
    max_open_risk_pct: float = Field(ge=0.1, le=20)
    max_correlated_positions: int = Field(ge=1, le=10)
    loss_streak_market: int = Field(ge=1, le=20)
    loss_streak_market_pause_h: float = Field(ge=0, le=168)
    loss_streak_total: int = Field(ge=1, le=50)
    loss_streak_total_pause_h: float = Field(ge=0, le=168)
    min_equity: float = Field(ge=0)
    # CDC V3 §2 : plafond de risque ouvert par groupe et risque NET par devise (% du capital)
    group_risk_pct: dict[str, float] = Field(default_factory=dict)
    max_currency_risk_pct: float | None = Field(default=None, ge=0.1, le=20)
    max_equity_drop_24h_pct: float = Field(ge=0.5, le=50)
    forex_weekend_start_utc: str = Field(pattern=WEEKDAY_HHMM)
    forex_weekend_end_utc: str = Field(pattern=WEEKDAY_HHMM)
    # A5 : positions liées = même groupe (au plus max_correlated_positions par groupe)
    correlation_groups: dict[str, list[str]] = Field(min_length=1)

    @field_validator("correlation_groups")
    @classmethod
    def _symbols(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        for group, symbols in v.items():
            for s in symbols:
                if not re.match(r"^[A-Z0-9]{3,20}$", s):
                    raise ValueError(f"groupe {group} : symbole invalide {s}")
        return v


class AiCfg(Strict):
    enabled: bool
    model: str = Field(pattern=r"^claude-[a-z0-9.-]+$")
    # l'IA ne peut que bloquer : un seuil bas lui donnerait trop de poids (CDC §5 : 70 %)
    min_reject_confidence: float = Field(ge=0.5, le=1)
    max_calls_decisions_per_day: int = Field(ge=0, le=500)
    max_calls_news_per_day: int = Field(ge=0, le=200)
    max_calls_translation_per_day: int = Field(default=0, ge=0, le=2000)
    timeout_s: float = Field(gt=0, le=60)


class GeoCfg(Strict):
    """Veille géopolitique (demande du propriétaire, 2026-11-10)."""
    enabled: bool
    official_feeds: list[str] = Field(max_length=20)       # comptent double
    media_feeds: list[str] = Field(max_length=30)
    keywords: list[Annotated[str, Field(min_length=3)]] = Field(min_length=1, max_length=200)
    confirm_sources: int = Field(ge=1, le=10)
    confirm_window_minutes: int = Field(ge=5, le=1440)
    block_hours: float = Field(ge=0, le=48)

    @field_validator("official_feeds", "media_feeds")
    @classmethod
    def _https(cls, v: list[str]) -> list[str]:
        for url in v:
            if not re.match(HTTPS_URL, url):
                raise ValueError(f"flux non HTTPS ou invalide : {url}")
        return v

    @model_validator(mode="after")
    def _no_duplicate_feed(self) -> GeoCfg:
        """Un même flux compté deux fois (ou officiel ET média) fausserait la règle des
        sources : refusé au démarrage (audit du 18 nov.)."""
        seen: set[str] = set()
        for url in list(self.official_feeds) + list(self.media_feeds):
            key = url.rstrip("/").lower()
            if key in seen:
                raise ValueError(f"flux en double : {url}")
            seen.add(key)
        return self


class Analysts(Strict):
    news_watch: NewsWatchCfg
    geopolitics: GeoCfg
    financial: FinancialCfg
    risk: RiskAnalystCfg
    ai: AiCfg
    shadow: list[str] = Field(default_factory=list, max_length=10)   # conseillers en ombre


# --- Coûts de trading et validation historique (CDC §3, §4) ---------------------------------

class PlatformCosts(Strict):
    fee_pct: float = Field(ge=0, le=1)                # frais par côté, % de la valeur
    spread_pct: float = Field(ge=0, le=1)             # spread moyen, % du prix (backtest)
    financing_daily_pct: float = Field(ge=0, le=1)    # financement CFD par nuit, % valeur
    # A5 : glissement d'un stop exécuté au marché (backtest), % du prix, en plus du spread
    stop_slippage_pct: float = Field(ge=0, le=2)


class Costs(Strict):
    binance: PlatformCosts
    capital: PlatformCosts

    def of(self, platform: str) -> PlatformCosts:
        return getattr(self, platform)


class ValidationCfg(Strict):
    months: int = Field(ge=1, le=36)                  # CDC §3 : 12 derniers mois
    min_profit_factor: float = Field(ge=0.5, le=5)    # CDC §3 : 1,1
    min_trades: int = Field(ge=1, le=1000)            # CDC §3 : 20
    warmup_candles: int = Field(ge=50, le=1000)
    # K3 : conditions réelles du compte (CDC §2 : 100 $, forex minimum 500 unités, levier 30)
    start_equity: float = Field(gt=0, le=1e9)
    # par marché Capital.com (l'or se compte en onces, le forex en unités) ; à vérifier J1
    capital_min_qty: dict[str, float] = Field(min_length=1)
    capital_leverage: dict[str, float] = Field(min_length=1)

    @model_validator(mode="after")
    def _positive(self) -> ValidationCfg:
        for name in ("capital_min_qty", "capital_leverage"):
            for symbol, v in getattr(self, name).items():
                if not v > 0:
                    raise ValueError(f"{name}.{symbol} doit être > 0")
        return self


# --- Moteur, rapports, tableau de bord, stockage --------------------------------------------

class EngineCfg(Strict):
    reconcile_every_cycles: int = Field(ge=1, le=100)           # CDC §6 : 10
    uncertain_order_pause_minutes: int = Field(ge=1, le=240)    # CDC §6 : 30
    emergency_alert_every: int = Field(ge=1, le=100)            # CDC §6 : 5 tentatives
    platform_reconnect_minutes: int = Field(ge=1, le=60)        # CDC §6 : 5
    watchdog_minutes: int = Field(ge=1, le=60)                  # CDC §8 : 5
    # A7 : capital enregistré au plus toutes les N min (et non à chaque cycle) ; borné à 10 min
    # car /pret mesure les coupures (<= 15 min) sur ces points
    equity_save_minutes: int = Field(ge=1, le=10)
    # M6 : un signal plus vieux que N min après la clôture de sa bougie n'est pas tradé
    signal_max_age_minutes: int = Field(ge=1, le=60)
    # 14 déc. (propriétaire) : aucune entrée automatique, chaque position est proposée puis
    # ouverte seulement après son clic ; la proposition expire N min après la clôture
    # 14 déc. (propriétaire) : reste inexpliqué ignoré jusqu'à cette valeur (USDT)
    ignored_balance_max_usdt: float = Field(default=0.5, ge=0, le=5)
    require_admissible: bool = False        # réel : seulement les couples « admissibles » V3
    owner_validation: bool = False
    proposal_valid_minutes: int = Field(default=60, ge=5, le=60)
    # 22 déc. : socle du RÉEL, lu seulement (dossier monté en lecture seule, propriété de root)
    socle_path: str = Field(default="/app/socle/socle_reel.yaml", min_length=1, max_length=200)
    # 22 déc. (DÉCISION DU PROPRIÉTAIRE, risque accepté) : False = le réel n'exige plus le socle
    # rempli ; la limite de perte ci-dessous reste le verrou. True (défaut) = socle obligatoire.
    socle_requis: bool = True
    perte_totale_max_usd: float = Field(default=10.0, gt=0, le=100)
    reel_depuis: str = Field(default="2026-12-22", pattern=r"^\d{4}-\d{2}-\d{2}$")
    # 27 déc. (propriétaire) : alerte Telegram si aucune position n'a été ouverte ni fermée depuis
    # N jours ; simple information, elle ne change aucune décision du robot
    alerte_sans_trade_jours: int = Field(default=2, ge=1, le=30)
    # 27 déc. (DÉCISION DU PROPRIÉTAIRE) : en réel, le robot remet lui-même sur le Spot l'argent
    # d'Earn FLEXIBLE (USDT/USDC, même compte, jamais de retrait) jusqu'à ce plafond sur le Spot
    rapatrier_earn: bool = False
    rapatrier_earn_plafond_usd: float = Field(default=100.0, gt=0, le=500)

    @field_validator("reel_depuis")
    @classmethod
    def _date_valide(cls, v: str) -> str:
        try:
            dt.date.fromisoformat(v)
        except ValueError as exc:
            raise ValueError("reel_depuis doit être une vraie date AAAA-MM-JJ") from exc
        return v


class Reports(Strict):
    morning_utc: str = Field(pattern=HHMM)
    audit_day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    audit_utc: str = Field(pattern=HHMM)


class Dashboard(Strict):
    port: int = Field(ge=1024, le=65535)
    refresh_seconds: int = Field(ge=2, le=300)


class Storage(Strict):
    demo_db: str
    live_db: str
    audits_dir: str

    @model_validator(mode="after")
    def _inside_data(self) -> Storage:
        for name in ("demo_db", "live_db", "audits_dir"):
            p = PurePosixPath(getattr(self, name))
            if p.is_absolute() or ".." in p.parts or p.parts[:1] != ("data",):
                raise ValueError(f"{name} doit être dans data/ (seul dossier inscriptible)")
        if self.demo_db == self.live_db:
            raise ValueError("les journaux démo et réel doivent être séparés")
        return self


# --- Racine ---------------------------------------------------------------------------------

class Settings(Strict):
    mode: Literal["demo", "live"]
    timeframe: Literal["1h"]
    cycle_seconds: int = Field(ge=10, le=600)
    platforms: Platforms
    markets: list[Market] = Field(min_length=1)
    strategies: Strategies
    risk: Risk
    analysts: Analysts
    engine: EngineCfg
    costs: Costs
    validation: ValidationCfg
    reports: Reports
    dashboard: Dashboard
    storage: Storage

    @model_validator(mode="after")
    def _unique_markets(self) -> Settings:
        seen = set()
        for m in self.markets:
            # R16 : un symbole par marché, toutes plateformes confondues (pauses, dernière
            # bougie vue et journal sont indexés par symbole)
            if m.symbol in seen:
                raise ValueError(f"marché en double : {m.symbol}")
            seen.add(m.symbol)
        return self

    @model_validator(mode="after")
    def _coherent_timings(self) -> Settings:
        """R16 : délais incompatibles entre eux = refus au démarrage."""
        if self.engine.watchdog_minutes * 60 <= self.cycle_seconds:
            raise ValueError("engine.watchdog_minutes doit dépasser la durée d'un cycle "
                             "(sinon fausse alerte « robot muet »)")
        if self.engine.signal_max_age_minutes * 60 <= 120 + self.cycle_seconds:
            raise ValueError("engine.signal_max_age_minutes trop court : un signal "
                             "Capital.com (bougie close + 2 min) ne serait jamais tradé")
        return self

    @property
    def db_path(self) -> str:
        return self.storage.live_db if self.mode == "live" else self.storage.demo_db


def _french(err: ValidationError) -> str:
    lines = []
    for e in err.errors():
        where = ".".join(str(p) for p in e["loc"]) or "(racine)"
        kind = e["type"]
        if kind == "extra_forbidden":
            msg = "paramètre inconnu"
        elif kind == "missing":
            msg = "paramètre obligatoire manquant"
        elif kind in ("float_parsing", "int_parsing", "int_from_float", "float_type",
                      "int_type"):
            msg = f"un nombre est attendu, reçu {e.get('input')!r}"
        elif kind == "bool_type":
            msg = f"true ou false attendu, reçu {e.get('input')!r}"
        elif kind == "string_type":
            msg = f"un texte est attendu, reçu {e.get('input')!r}"
        elif kind in ("list_type", "dict_type", "model_type"):
            msg = "structure invalide (liste ou section attendue)"
        elif kind.startswith(("greater", "less")):
            msg = f"valeur hors bornes ({e['msg']})"
        elif kind == "string_pattern_mismatch":
            msg = "format invalide"
        elif kind == "literal_error":
            msg = f"valeur non autorisée ({e['msg']})"
        elif kind == "value_error":
            msg = str(e.get("ctx", {}).get("error", e["msg"]))
        else:
            msg = e["msg"]
        lines.append(f"  - {where} : {msg}")
    return "configuration invalide\n" + "\n".join(lines)


def load_env(path: str | Path = ".env", environ: dict | None = None) -> dict[str, str]:
    """Variables d'environnement complétées par le fichier .env local (hors Docker).
    Une variable déjà définie dans l'environnement n'est JAMAIS écrasée par le fichier.
    os.environ n'est pas modifié : les secrets restent dans le dictionnaire renvoyé."""
    from dotenv import dotenv_values

    env = dict(os.environ if environ is None else environ)
    p = Path(path)
    if p.is_file():
        for key, value in dotenv_values(p).items():
            if value is not None and key not in env:
                env[key] = value
    return env


def load_settings(path: str | Path = "config/config.yaml", env: dict | None = None) -> Settings:
    env = load_env() if env is None else env
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        # décision du propriétaire (14 déc.) : le serveur choisit le mode sans modifier l'image
        # (CI et CD démarrent sans .env, donc en démo). Les garde-fous du réel restent ci-dessous.
        if isinstance(raw, dict) and env.get("TRADEBOT_MODE"):
            raw["mode"] = env["TRADEBOT_MODE"]
        settings = Settings.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(_french(exc)) from None
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"lecture de {path} impossible : {exc}") from None

    if settings.mode == "live":
        if env.get("CONFIRM_LIVE_TRADING") != "OUI":
            raise ConfigError("mode réel refusé : CONFIRM_LIVE_TRADING=OUI manquant")
        if len(env.get("DASHBOARD_PASSWORD", "")) < 12:
            raise ConfigError("mode réel refusé : mot de passe du tableau de bord < 12 caractères")
    return settings
