"""Disjoncteurs (CDC §4, décisions A3 par plateforme, A4 or = forex, A8 ouvertures/jour UTC)."""
from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tradebot.journal import Journal
from tradebot.risk.breakers import Breakers, utc_midnight
from tradebot.settings import load_settings

RISK = load_settings("config/config.yaml", env={}).risk
T0 = datetime(2026, 11, 9, 10, 0, tzinfo=UTC).timestamp()


@pytest.fixture
def clock():
    return {"now": T0}


@pytest.fixture
def br(clock):
    return Breakers(RISK, clock=lambda: clock["now"])


def _rows(*platforms):
    return [{"platform": p, "market": f"M{i}"} for i, p in enumerate(platforms)]


# --- perte du jour (3 %) ---------------------------------------------------------------------

def test_daily_loss_pauses_entries_until_next_utc_day(br, clock):
    assert br.update_equity("binance", 100.0) == []
    assert br.update_equity("binance", 98.0) == []
    assert br.update_equity("binance", 97.0) == ["pause_jour"]
    assert "perte du jour" in br.can_enter("binance", [], 0)
    clock["now"] = utc_midnight(T0) + 86_400 + 60          # lendemain 00:01 UTC
    assert br.update_equity("binance", 97.0) == ["reprise_jour"]
    assert br.can_enter("binance", [], 0) is None


def test_breakers_are_per_platform(br):
    br.update_equity("binance", 100.0)
    br.update_equity("binance", 96.0)                     # binance en pause
    br.update_equity("capital", 100.0)
    assert br.can_enter("binance", [], 0) is not None
    assert br.can_enter("capital", [], 0) is None         # A3 : l'autre plateforme continue


# --- décision D2 : règle 1 (10 %) et plancher (20 %), jamais de fermeture ---------------------

def test_drawdown_of_10_pct_is_rule_1_and_never_blocks_by_itself(tmp_path, clock):
    """Règle 1 : 99 <= 110 x 0,90 -> événement « regle1 » (le moteur met en pause, rien n'est
    fermé) ; les disjoncteurs eux-mêmes ne bloquent pas (la pause a une origine dans le
    moteur). La référence repart du niveau atteint : pas de redéclenchement immédiat."""
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    br = Breakers(RISK, journal, clock=lambda: clock["now"])
    br.update_equity("capital", 100.0)
    for day, equity in enumerate([110.0, 107.0, 104.0, 101.0, 99.0]):  # pertes < 3 %/jour
        clock["now"] = T0 + (day + 1) * 86_400
        events = br.update_equity("capital", equity)
    assert events == ["regle1"]
    assert br.can_enter("capital", [], 0) is None
    clock["now"] += 86_400
    assert br.update_equity("capital", 98.0) == []        # pas de nouvelle baisse de 10 %


def test_floor_of_20_pct_persists_until_the_owner_resumes(tmp_path, clock):
    """Plancher : baisse de 20 % depuis le plus haut -> « plancher », gardé au redémarrage,
    levé seulement par ▶ Reprendre (rearm), qui repart du capital actuel."""
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    br = Breakers(RISK, journal, clock=lambda: clock["now"])
    br.update_equity("capital", 100.0)
    events = []
    for day, equity in enumerate([97.0, 94.0, 91.0, 88.0, 85.0, 82.0, 79.0]):
        clock["now"] = T0 + (day + 1) * 86_400
        events += br.update_equity("capital", equity)
    assert "plancher" in events and events.count("plancher") == 1
    restarted = Breakers(RISK, journal, clock=lambda: clock["now"])
    assert restarted.floor_reached("capital")
    restarted.rearm("capital")                            # ▶ Reprendre du propriétaire
    assert not restarted.floor_reached("capital")
    clock["now"] += 86_400
    assert "plancher" not in restarted.update_equity("capital", 78.0)


# --- lecture du capital à confirmer (> 10 %) ---------------------------------------------------

def test_isolated_aberrant_read_triggers_nothing(br):
    br.update_equity("binance", 100.0)
    assert br.update_equity("binance", 50.0) == ["lecture_a_confirmer"]   # erreur de lecture
    assert br.update_equity("binance", 100.0) == []                         # retour normal
    assert br.can_enter("binance", [], 0) is None
    assert br.states["binance"].peak == 100.0


def test_drop_confirmed_on_next_cycle_triggers(br):
    br.update_equity("binance", 100.0)
    assert br.update_equity("binance", 80.0) == ["lecture_a_confirmer"]
    assert set(br.update_equity("binance", 80.0)) == {"pause_jour", "pause_semaine", "regle1", "plancher"}


def test_isolated_spike_does_not_inflate_the_peak(br):
    br.update_equity("binance", 100.0)
    br.update_equity("binance", 1000.0)                   # lecture aberrante vers le haut
    br.update_equity("binance", 100.0)
    assert br.states["binance"].peak == 100.0             # sinon fausse baisse de 90 % ensuite


@settings(deadline=None, max_examples=200)
@given(base=st.floats(50, 10_000),
       outlier=st.one_of(st.floats(0.0001, 0.85), st.floats(1.15, 100)),   # lecture aberrante
       position=st.integers(1, 20),
       noise=st.lists(st.floats(-0.005, 0.005), min_size=25, max_size=25))
def test_any_single_aberrant_read_never_triggers_a_breaker(base, outlier, position, noise):
    br = Breakers(RISK, clock=lambda: T0)
    for i, n in enumerate(noise):
        equity = base * (outlier if i == position else 1 + n)
        events = br.update_equity("binance", equity)
        assert "pause_jour" not in events and "arret_securite" not in events
    assert br.can_enter("binance", [], 0) is None


# --- limites d'entrée ---------------------------------------------------------------------------

def test_four_positions_maximum_all_platforms(br):
    assert br.can_enter("binance", _rows("binance", "capital", "binance"), 0) is None
    assert "4 positions" in br.can_enter("binance", _rows("binance", "capital", "binance",
                                                          "binance"), 0)


def test_two_forex_positions_maximum_gold_included(br):
    rows = _rows("capital", "capital")                    # par exemple EURUSD + GOLD (A4)
    assert "forex" in br.can_enter("capital", rows, 0)
    assert br.can_enter("binance", rows, 0) is None       # la crypto n'est pas concernée


def test_ten_trades_per_day(br):
    assert br.can_enter("binance", [], 9) is None
    assert "10 trades" in br.can_enter("binance", [], 10)


def test_trades_counted_from_utc_midnight(tmp_path):
    t = {"now": utc_midnight(T0) - 60}                    # veille 23:59 UTC
    journal = Journal(tmp_path / "tradebot_demo.db", "demo", clock=lambda: t["now"])
    journal.open_position("a", "binance", "BTCUSDT", "buy", 1, 100, 98, 104, client_id="a")
    t["now"] = T0
    journal.open_position("b", "binance", "ETHUSDT", "buy", 1, 100, 98, 104, client_id="b")
    assert journal.count_opened_since(utc_midnight(T0)) == 1


# --- tests adverses (rapport du testeur n° 12, 13, 15 ; audit M3, M5) ---------------------------

class BrokenJournal(Journal):
    """Base illisible à la demande (disque débranché, erreur d'E/S)."""
    broken = False

    def _ensure_connection(self):
        from tradebot.journal import JournalUnavailable

        if self.broken:
            raise JournalUnavailable("disk I/O error", len(self._pending))
        return super()._ensure_connection()


def test_adv12_steady_crash_cannot_hide_behind_equity_confirmation():
    br = Breakers(RISK, clock=lambda: T0)
    assert br.update_equity("binance", 100.0) == []
    events: list[str] = []
    for eq in (89, 87, 85, 83, 81, 79, 77, 75, 73, 71, 69):   # krach régulier : -31 %
        events += br.update_equity("binance", float(eq))
    assert "regle1" in events and "plancher" in events and br.floor_reached("binance")


def test_isolated_aberrant_reading_is_still_ignored():
    br = Breakers(RISK, clock=lambda: T0)
    br.update_equity("binance", 100.0)
    assert br.update_equity("binance", 10.0) == ["lecture_a_confirmer"]
    assert br.update_equity("binance", 100.0) == []
    assert not br.safety_stopped("binance")


def test_adv13_unreadable_journal_at_restart_never_erases_the_floor(tmp_path):
    j = BrokenJournal(tmp_path / "data" / "tradebot_demo.db", "demo")
    br = Breakers(RISK, j, clock=lambda: T0)
    br.update_equity("capital", 100.0)
    br.update_equity("capital", 92.0)
    br.update_equity("capital", 80.0)
    assert "plancher" in br.update_equity("capital", 80.0)        # -20 % confirmé
    j.broken = True                              # redémarrage, base illisible
    br2 = Breakers(RISK, j, clock=lambda: T0 + 60)
    assert br2.update_equity("capital", 85.0) == ["etat_inconnu"]
    entry = br2.can_enter("capital", [], 0)
    j.broken = False                             # la base revient : rejeu des écritures
    j.flush()
    br3 = Breakers(RISK, j, clock=lambda: T0 + 120)
    assert br3.floor_reached("capital"), "plancher effacé du journal"
    assert entry is not None, "entrée permise alors que l'état des disjoncteurs est inconnu"
    assert br2.floor_reached("capital")          # relu dès que le journal revient


def test_adv15_corrupt_breaker_state_is_a_prudent_safety_stop(tmp_path):
    j = Journal(tmp_path / "data" / "tradebot_demo.db", "demo")
    j.set_state("breakers:binance", '{"day": "2026-11-09", "peak": 1')   # JSON tronqué
    br = Breakers(RISK, j, clock=lambda: T0)
    assert br.safety_stopped("binance")
    assert br.can_enter("binance", [], 0) is not None
    assert "etat_corrompu" in br.update_equity("binance", 100.0)         # alerte une fois


def test_r15_breaker_state_with_wrong_types_is_a_prudent_safety_stop(tmp_path):
    """Testeur adverse R15 : JSON valide mais mal typé : arrêt de sécurité prudent, jamais
    de TypeError ni de disjoncteur désactivé."""
    j = Journal(tmp_path / "data" / "tradebot_demo.db", "demo")
    j.set_state("breakers:binance", '{"day": "2026-11-09", "peak": null, "last": "cent"}')
    br = Breakers(RISK, j, clock=lambda: T0)
    assert br.safety_stopped("binance")
    br.update_equity("binance", 100.0)


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), float("-inf")])
def test_non_finite_equity_never_freezes_the_peak(bad):
    """Audit trading du 30 nov. : une lecture « inf » figeait le plus haut à l'infini ; une
    vraie baisse de 50 % ne déclenchait plus l'arrêt de sécurité."""
    br = Breakers(RISK, clock=lambda: T0)
    br.update_equity("binance", 100.0)
    assert br.update_equity("binance", bad) == ["lecture_a_confirmer"]
    br.update_equity("binance", 50.0)
    assert "plancher" in br.update_equity("binance", 50.0)


def test_drawdown_bound_needs_two_readings_and_never_moves_the_peak():
    """Audit du 30 nov. : contrôle de baisse sur borne haute pendant un ordre incertain."""
    br = Breakers(RISK, clock=lambda: T0)
    br.update_equity("binance", 100.0)
    assert br.check_drawdown_bound("binance", 95.0) == []
    assert br.check_drawdown_bound("binance", 80.0) == []           # 1re lecture
    assert br.check_drawdown_bound("binance", 200.0) == []          # remise à zéro
    assert br.check_drawdown_bound("binance", 80.0) == []
    assert br.check_drawdown_bound("binance", 80.0) == ["regle1", "plancher"]
    assert br._state("binance").peak == 100.0
    assert br.check_drawdown_bound("binance", float("inf")) == []


# --- 21 déc. : un virement vers Earn n'est pas une perte (le plancher comptait -100 %) ---------

def test_withdrawal_to_earn_is_not_a_loss_and_never_triggers_the_floor(br):
    """Régression : 46,52 $ en Spot puis 0 $ (argent placé en Earn par le propriétaire) donnait
    « baisse de 100 % » et bloquait tout. Sans position ni perte, la baisse est un retrait."""
    br.update_equity("binance", 46.52)
    assert br.update_equity("binance", 0.5, True, 0.0) == ["lecture_a_confirmer"]
    events = br.update_equity("binance", 0.5, True, 0.0)           # confirmée au cycle suivant
    assert "retrait_detecte" in events and "plancher" not in events and "pause_jour" not in events
    assert br.floor_reached("binance") == ""
    assert br.drawdown_pct("binance") == pytest.approx(0.0)
    assert br.can_enter("binance", [], 0) is None


def test_a_real_loss_is_never_taken_for_a_withdrawal(br):
    """Une perte qu'expliquent des trades clôturés reste une perte : plancher et pause jouent."""
    br.update_equity("binance", 100.0)
    events = br.update_equity("binance", 96.0, True, 4.0)          # 4 $ perdus par des trades
    assert "retrait_detecte" not in events and "pause_jour" in events


def test_without_the_engine_certificate_a_drop_is_always_a_loss(br):
    """Position ouverte (withdrawal_ok = False) : jamais de retrait supposé."""
    br.update_equity("binance", 100.0)
    br.update_equity("binance", 70.0)
    events = br.update_equity("binance", 70.0)
    assert "retrait_detecte" not in events and "pause_jour" in events


def test_loss_after_a_withdrawal_is_measured_from_the_new_level(br, clock):
    br.update_equity("binance", 100.0)
    br.update_equity("binance", 50.0, True, 0.0)
    br.update_equity("binance", 50.0, True, 0.0)                   # retrait de 50 $
    clock["now"] += 86_400 * 2
    assert "plancher" not in br.update_equity("binance", 45.0, False, 0.0)   # -10 % du nouveau niveau
    clock["now"] += 86_400 * 2
    br.update_equity("binance", 42.0, False, 0.0)
    clock["now"] += 86_400 * 2
    assert "plancher" in br.update_equity("binance", 39.9, False, 0.0)       # -20,2 % du nouveau plus haut (50)
