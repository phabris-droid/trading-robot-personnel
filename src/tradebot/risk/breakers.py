"""Disjoncteurs (CDC §4, décisions A3, A4, A8).

Par plateforme (A3) :
- perte du jour >= 3 % (depuis le capital de 00:00 UTC) : pause des entrées, reprise
  automatique le lendemain UTC ;
- RÈGLE 1 (décision D2, 30 nov.) : baisse >= max_drawdown_pct (10 %) depuis le plus haut ->
  événement « regle1 » : le moteur met les entrées de la plateforme en pause (JAMAIS de
  fermeture) ; la référence repart du niveau atteint (une nouvelle baisse de 10 % depuis le
  plus haut suivant redéclenche) ;
- PLANCHER : baisse >= rules.floor_pct (20 %) depuis le plus haut -> événement « plancher » :
  pause sans reprise automatique (seul ▶ Reprendre la lève, et réarme les références) ;
- état enregistré illisible -> « etat_corrompu » : pause prudente, reprise manuelle.
L'état est persistant (journal) et survit à un redémarrage du robot.
Toutes plateformes :
- 4 positions ouvertes au maximum ; au plus 2 positions forex, l'or compris (A4) ;
- 10 trades par jour au maximum : ouvertures, jour UTC (A8).
Lecture du capital : une variation de plus de 10 % sur un seul cycle (baisse OU hausse) doit
être confirmée au cycle suivant avant d'être prise en compte : une lecture aberrante isolée
ne déclenche rien et ne gonfle pas le plus haut.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from tradebot.journal import JournalUnavailable
from tradebot.settings import Risk

FOREX_PLATFORMS = {"capital"}       # Capital.com : EURUSD, GBPUSD et GOLD (l'or compte, A4)


# Une baisse non expliquée par des pertes n'est un retrait qu'au-delà de ces seuils (frais, poussières)
WITHDRAWAL_MIN_USDT = 0.5
WITHDRAWAL_MIN_FRACTION = 0.02


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d")


def utc_week(ts: float) -> str:
    year, week, _ = datetime.fromtimestamp(ts, UTC).isocalendar()
    return f"{year}-S{week:02d}"


def utc_midnight(ts: float) -> int:
    d = datetime.fromtimestamp(ts, UTC)
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


@dataclass
class PlatformState:
    day: str = ""
    day_start: float = 0.0            # capital à 00:00 UTC (première lecture du jour)
    peak: float = 0.0                 # plus haut confirmé
    last: float = 0.0                 # dernière lecture confirmée
    pending: float | None = None      # lecture en attente de confirmation (> 10 %)
    paused_day: str = ""              # jour UTC de la pause « perte du jour »
    week: str = ""                    # semaine ISO (UTC) en cours
    week_start: float = 0.0            # capital à la première lecture de la semaine
    paused_week: str = ""             # semaine de la pause « perte de la semaine »
    safety_stop: str = ""             # ancien arrêt de sécurité / état corrompu (vide = aucun)
    rule1_ref: float = 0.0            # D2 : plus haut depuis le dernier déclenchement règle 1
    floor_hit: str = ""               # D2 : raison du plancher atteint (vide = non atteint)



def _check_types(s: PlatformState) -> None:
    """R15 : un état aux types faux (plus haut nul, texte à la place d'un nombre) est traité
    comme corrompu : arrêt de sécurité prudent, jamais un disjoncteur désactivé."""
    numbers = (s.day_start, s.peak, s.last, s.rule1_ref, s.week_start)
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in numbers):
        raise TypeError("nombres attendus")
    if s.pending is not None and not isinstance(s.pending, (int, float)):
        raise TypeError("lecture en attente illisible")
    texts = (s.day, s.paused_day, s.safety_stop, s.floor_hit, s.week, s.paused_week)
    if not all(isinstance(x, str) for x in texts):
        raise TypeError("textes attendus")

class Breakers:
    def __init__(self, risk: Risk, journal=None, clock: Callable[[], float] = time.time):
        self.risk = risk
        self.journal = journal
        self._clock = clock
        self.states: dict[str, PlatformState] = {}
        self.unknown: set[str] = set()      # M3 : état illisible (journal en panne) -> prudence
        self._corrupt_events: set[str] = set()
        self._bound_hits: dict[str, int] = {}   # baisse sur borne haute (ordre incertain)

    # --- persistance --------------------------------------------------------------------------

    def _state(self, platform: str) -> PlatformState:
        """État de la plateforme. M3 / ADV13 : journal illisible -> état INCONNU, jamais mis
        en cache ni sauvegardé (sinon il écraserait l'arrêt de sécurité enregistré) ; relu au
        prochain appel. ADV15 : état enregistré corrompu -> arrêt de sécurité par prudence."""
        if platform in self.states:
            return self.states[platform]
        saved = None
        if self.journal is not None:
            try:
                saved = self.journal.get_state(f"breakers:{platform}")
            except JournalUnavailable:
                self.unknown.add(platform)
                return PlatformState()
        self.unknown.discard(platform)
        state = PlatformState()
        if saved:
            try:
                state = PlatformState(**json.loads(saved))
                _check_types(state)                 # R15 : JSON valide mais mal typé
            except (TypeError, ValueError):
                state = PlatformState(safety_stop="état des disjoncteurs illisible dans le "
                                                  "journal : vérification manuelle")
                self._corrupt_events.add(platform)
        self.states[platform] = state
        if platform in self._corrupt_events:
            self._save(platform)
        return state

    def _save(self, platform: str) -> None:
        if self.journal is not None:
            # journal indisponible : écriture gardée en mémoire et rejouée plus tard
            with suppress(JournalUnavailable):
                self.journal.set_state(f"breakers:{platform}",
                                       json.dumps(asdict(self.states[platform])))

    # --- lecture du capital -------------------------------------------------------------------

    def update_equity(self, platform: str, equity: float, withdrawal_ok: bool = False,
                      explained_loss: float = 0.0) -> list[str]:
        """Prend en compte une lecture du capital. Renvoie les événements déclenchés :
        « pause_jour », « regle1 », « plancher », « etat_corrompu »,
        « reprise_jour », « lecture_a_confirmer », « retrait_detecte ».

        `withdrawal_ok` : le moteur certifie qu'aucune position ni ordre n'est en cours sur la
        plateforme. Une baisse du capital que `explained_loss` (pertes des trades clôturés
        depuis la dernière lecture) n'explique pas est alors un RETRAIT du propriétaire (argent
        placé en Earn, viré ailleurs) et non une perte : les références (plus haut, règle 1,
        début du jour et de la semaine) baissent du même montant. Sans cela, le plancher
        comptait un virement vers Earn comme une perte de 100 %."""
        s = self._state(platform)
        if platform in self.unknown:
            return ["etat_inconnu"]              # rien n'est évalué ni sauvegardé
        now = self._clock()
        today = utc_day(now)
        events: list[str] = []
        if platform in self._corrupt_events:
            self._corrupt_events.discard(platform)
            events.append("etat_corrompu")
        # audit du 30 nov. : « inf » passait ce test et figeait le plus haut à l'infini
        # (arrêt de sécurité désactivé pour toujours) : toute valeur non finie est ignorée
        if not (isinstance(equity, (int, float)) and math.isfinite(equity) and equity > 0):
            return events + ["lecture_a_confirmer"]
        # variation > 10 % sur un cycle : confirmée au cycle suivant avant d'être retenue
        if s.last > 0 and abs(equity - s.last) / s.last * 100 > self.risk.equity_drop_confirm_pct:
            # M5 / ADV12 : confirmée si la lecture en attente allait dans le MÊME sens (un krach
            # régulier ne peut pas se cacher derrière des remises en attente successives)
            same_way = s.pending is not None and (s.pending - s.last) * (equity - s.last) > 0
            if not same_way:
                s.pending = equity
                self._save(platform)
                return events + ["lecture_a_confirmer"]
        s.pending = None
        if withdrawal_ok and s.last > 0 and equity < s.last:
            moved = (s.last - equity) - max(0.0, explained_loss)
            if moved >= max(WITHDRAWAL_MIN_USDT, s.last * WITHDRAWAL_MIN_FRACTION):
                self._rebase_after_withdrawal(s, moved, equity)
                events.append("retrait_detecte")
        s.last = equity
        if s.day != today:                       # nouveau jour UTC
            if s.paused_day and s.paused_day != today:
                events.append("reprise_jour")
            s.day, s.day_start, s.paused_day = today, equity, ""
        week = utc_week(now)
        if s.week != week:                       # nouvelle semaine (lundi 00 h UTC)
            if s.paused_week:
                events.append("reprise_semaine")
            s.week, s.week_start, s.paused_week = week, equity, ""
        s.peak = max(s.peak, equity)
        s.rule1_ref = max(s.rule1_ref or s.peak, equity)
        if s.day_start > 0 and not s.paused_day:
            loss = (s.day_start - equity) / s.day_start * 100
            if loss >= self.risk.daily_loss_pct:
                s.paused_day = today
                events.append("pause_jour")
        if s.week_start > 0 and not s.paused_week:
            if (s.week_start - equity) / s.week_start * 100 >= self.risk.weekly_loss_pct:
                s.paused_week = week
                events.append("pause_semaine")
        events += self._drawdown_events(s, equity)
        self._save(platform)
        return events

    @staticmethod
    def _rebase_after_withdrawal(s: PlatformState, amount: float, equity: float) -> None:
        """Retire `amount` des références : le retrait n'est pas une perte du robot."""
        s.peak = max(s.peak - amount, equity)
        s.rule1_ref = max(s.rule1_ref - amount, equity) if s.rule1_ref > 0 else 0.0
        s.day_start = s.day_start - amount if s.day_start - amount > 0 else equity
        s.week_start = s.week_start - amount if s.week_start - amount > 0 else equity

    def _drawdown_events(self, s: PlatformState, equity: float) -> list[str]:
        """D2 : règle 1 (baisse depuis la référence) et plancher (baisse depuis le plus haut).
        Aucun de ces événements ne ferme quoi que ce soit : le moteur met en pause."""
        events = []
        if s.rule1_ref > 0 and (s.rule1_ref - equity) / s.rule1_ref * 100                 >= self.risk.max_drawdown_pct:
            s.rule1_ref = equity                 # référence réarmée au niveau atteint
            events.append("regle1")
        if s.peak > 0 and not s.floor_hit:
            drawdown = (s.peak - equity) / s.peak * 100
            if drawdown >= self.risk.rules.floor_pct:
                s.floor_hit = (f"baisse de {drawdown:.1f} % depuis le plus haut "
                               f"({s.peak:.2f} -> {equity:.2f})")
                events.append("plancher")
        return events

    def drawdown_pct(self, platform: str) -> float:
        """Baisse actuelle depuis le plus haut (%), pour les alertes."""
        s = self._state(platform)
        return (s.peak - s.last) / s.peak * 100 if s.peak > 0 and s.last > 0 else 0.0

    def size_multiplier(self, platform: str) -> float:
        """CDC V3 §5 : multiplicateur de taille selon la baisse depuis le plus haut."""
        drawdown, mult = self.drawdown_pct(platform), 1.0
        for level, value in sorted(self.risk.drawdown_scaling):
            if drawdown >= level:
                mult = min(mult, max(0.0, min(value, 1.0)))   # ne fait que réduire
        return mult

    def rearm(self, platform: str) -> None:
        """▶ Reprendre du propriétaire : plancher et ancien arrêt levés, références repartent
        du capital actuel (sinon le plancher se redéclencherait aussitôt)."""
        s = self._state(platform)
        if platform in self.unknown:
            raise JournalUnavailable("état des disjoncteurs illisible", 0)
        if s.floor_hit or s.safety_stop:
            s.peak = s.last or s.peak
        s.floor_hit, s.safety_stop = "", ""
        s.rule1_ref = s.last or s.rule1_ref
        self._bound_hits.pop(platform, None)
        self._save(platform)

    def floor_reached(self, platform: str) -> str:
        return self._state(platform).floor_hit

    def check_drawdown_bound(self, platform: str, upper_bound: float) -> list[str]:
        """Audit du 30 nov. : pendant un ordre incertain (M4-b), le capital lu n'est pas retenu
        (achat peut-être exécuté mais non compté). Le moteur passe une BORNE HAUTE du capital
        réel (capital lu + valeur de l'ordre incertain). Si même cette borne franchit la règle 1
        ou le plancher, 2 lectures de suite, la baisse est réelle : mêmes événements que
        update_equity (pause, jamais de fermeture). Le plus haut n'est jamais modifié."""
        s = self._state(platform)
        ok = (isinstance(upper_bound, (int, float)) and math.isfinite(upper_bound)
              and upper_bound > 0)
        if platform in self.unknown or not ok or s.peak <= 0:
            self._bound_hits.pop(platform, None)
            return []
        ref = s.rule1_ref or s.peak
        hit_rule1 = (ref - upper_bound) / ref * 100 >= self.risk.max_drawdown_pct
        hit_floor = (not s.floor_hit and (s.peak - upper_bound) / s.peak * 100
                     >= self.risk.rules.floor_pct)
        if not (hit_rule1 or hit_floor):
            self._bound_hits.pop(platform, None)
            return []
        self._bound_hits[platform] = self._bound_hits.get(platform, 0) + 1
        if self._bound_hits[platform] < 2:
            return []
        self._bound_hits.pop(platform, None)
        events = self._drawdown_events(s, upper_bound)
        self._save(platform)
        return events

    # --- contrôles d'entrée -------------------------------------------------------------------

    def can_enter(self, platform: str, open_rows: list[dict], trades_today: int,
                  forced: bool = False) -> str | None:
        """Raison du refus d'une nouvelle entrée, ou None si elle est permise. `forced` :
        ouverture forcée par le propriétaire (D2) : la pause « perte du jour » ne bloque pas,
        toutes les LIMITES restent (positions, forex, trades du jour, état illisible)."""
        s = self._state(platform)
        if platform in self.unknown:
            return "état des disjoncteurs inconnu (journal illisible) : entrées refusées"
        if s.safety_stop:
            return f"état prudent ({s.safety_stop}) : ▶ Reprendre après vérification"
        if s.paused_day == utc_day(self._clock()) and not forced:
            return f"perte du jour >= {self.risk.daily_loss_pct:g} % : reprise demain (UTC)"
        if s.paused_week == utc_week(self._clock()) and not forced:
            return f"perte de la semaine >= {self.risk.weekly_loss_pct:g} % : reprise lundi (UTC)"
        if len(open_rows) >= self.risk.max_open_positions:
            return f"{self.risk.max_open_positions} positions maximum, toutes plateformes"
        if platform in FOREX_PLATFORMS:
            forex = sum(1 for r in open_rows if r.get("platform") in FOREX_PLATFORMS)
            if forex >= self.risk.max_forex_positions:
                return f"{self.risk.max_forex_positions} positions forex maximum (or compris)"
        if trades_today >= self.risk.max_trades_per_day:
            return f"{self.risk.max_trades_per_day} trades par jour maximum"
        return None

    def safety_stopped(self, platform: str) -> str:
        return self._state(platform).safety_stop
