"""Socle du RÉEL (mission « sécurité du réel », 22 déc. 2026).

En réel, aucune nouvelle entrée sans socle présent, lisible, valide et REMPLI, par aucun chemin :
signal automatique, bouton autonome, proposition validée, ouverture forcée (/ouvrir et tableau
de bord). Les positions déjà ouvertes restent gérées. Le démo est inchangé."""
import copy
import dataclasses
import inspect
import json
from pathlib import Path

import pytest
import yaml
from test_engine_integration import DATA, SETTINGS, FakeBroker

from tradebot.engine import Engine
from tradebot.interfaces import reports
from tradebot.interfaces.telegram_bot import Commands
from tradebot.journal import Journal
from tradebot.risk import socle
from tradebot.settings import load_settings

MODELE = Path("deploy/socle_reel.exemple.yaml")
OWNER = 42


def _rempli() -> dict:
    """Le modèle du dépôt, complété de résultats qui respectent tous les critères figés."""
    d = yaml.safe_load(MODELE.read_text(encoding="utf-8"))
    d["resultats_essai"] = {
        "trades_fermes": 420, "gain_moyen_r": 0.08, "t": 2.4, "hasard": 0.04,
        "baisse_maximale_usd": 8.0, "gain_annuel_usd": 9.0,
        "gain_positif_avec_frais_doubles": True, "meilleur_que_acheter_garder_btc": True}
    d["autorisation"] = {"reel_autorise": True, "autorise_le": "2029-12-31"}
    return d


def _ecrire(tmp_path, donnees) -> Path:
    chemin = tmp_path / "socle_reel.yaml"
    chemin.write_text(yaml.safe_dump(donnees, allow_unicode=True), encoding="utf-8")
    return chemin


# --- le fichier ---------------------------------------------------------------------------------

def test_the_shipped_template_is_locked():
    """Le modèle du dépôt n'est volontairement PAS rempli : le copier ne débloque rien."""
    verdict = socle.verifier(MODELE)
    assert not verdict.rempli and "non rempli" in verdict.raison


def test_a_filled_socle_is_accepted(tmp_path):
    assert socle.verifier(_ecrire(tmp_path, _rempli())).rempli


def test_absent_unreadable_or_malformed_file_is_refused(tmp_path):
    assert "absent" in socle.verifier(tmp_path / "rien.yaml").raison
    assert "absent" in socle.verifier(tmp_path).raison                   # un dossier, pas un fichier
    binaire = tmp_path / "b.yaml"
    binaire.write_bytes(b"\xff\xfe\x00\x00 pas du texte")
    assert "illisible" in socle.verifier(binaire).raison
    cassé = tmp_path / "c.yaml"
    cassé.write_text("a: [oups", encoding="utf-8")
    assert "illisible" in socle.verifier(cassé).raison
    liste = tmp_path / "l.yaml"
    liste.write_text("- 1\n- 2\n", encoding="utf-8")
    assert "invalide" in socle.verifier(liste).raison
    gros = tmp_path / "g.yaml"
    gros.write_text("# " + "x" * 20_000, encoding="utf-8")
    assert "illisible" in socle.verifier(gros).raison


def _variante(modif):
    d = copy.deepcopy(_rempli())
    modif(d)
    return d


@pytest.mark.parametrize("modif", [
    lambda d: d["resultats_essai"].pop("t"),                                   # valeur manquante
    lambda d: d.pop("limite_perte"),                                           # section manquante
    lambda d: d["resultats_essai"].update(trades_fermes=-1),                   # négative
    lambda d: d["resultats_essai"].update(gain_annuel_usd=float("nan")),       # non finie
    lambda d: d["resultats_essai"].update(t=float("inf")),
    lambda d: d["resultats_essai"].update(hasard=1.5),                         # hors bornes
    lambda d: d["resultats_essai"].update(t="2.4"),                            # texte, pas nombre
    lambda d: d["resultats_essai"].update(gain_moyen_r=True),                  # booléen, pas nombre
    lambda d: d["autorisation"].update(reel_autorise="oui"),                   # pas un booléen
    lambda d: d["limite_perte"].update(reel_depuis="14/12/2026"),              # date mal écrite
    lambda d: d["limite_perte"].update(perte_totale_max_usd=-5),
    lambda d: d.update(version=2),
    lambda d: d.update(inconnu=1),                                             # clé inconnue
    lambda d: d["criteres"].update(hasard_maximum=0),
])
def test_invalid_values_are_refused(tmp_path, modif):
    verdict = socle.verifier(_ecrire(tmp_path, _variante(modif)))
    assert not verdict.rempli and "invalide" in verdict.raison


@pytest.mark.parametrize("champ,valeur", [
    ("trades_fermes", 399),                           # critère : 400 trades fermés
    ("gain_moyen_r", 0.049),                          # +0,05 R
    ("t", 1.99),                                      # t d'au moins 2
    ("hasard", 0.10),                                 # strictement moins de 0,10
    ("baisse_maximale_usd", 10.01),                   # 10 $ au plus
    ("gain_annuel_usd", 5.0),                         # strictement plus de 5 $
    ("gain_positif_avec_frais_doubles", False),
    ("meilleur_que_acheter_garder_btc", False),
])
def test_each_unmet_criterion_keeps_the_socle_unfilled(tmp_path, champ, valeur):
    d = _rempli()
    d["resultats_essai"][champ] = valeur
    verdict = socle.verifier(_ecrire(tmp_path, d))
    assert not verdict.rempli and "non rempli" in verdict.raison


def test_the_file_can_only_be_stricter_than_the_frozen_criteria(tmp_path):
    laxiste = _rempli()
    laxiste["criteres"] = {"trades_fermes_minimum": 10, "gain_moyen_minimum_r": 0.0,
                           "t_minimum": 0.5, "hasard_maximum": 0.9,
                           "baisse_maximale_usd_maximum": 50, "gain_annuel_minimum_usd": 0}
    laxiste["resultats_essai"].update(trades_fermes=50, gain_moyen_r=0.02, t=1.0, hasard=0.5,
                                      baisse_maximale_usd=30.0, gain_annuel_usd=1.0)
    assert not socle.verifier(_ecrire(tmp_path, laxiste)).rempli           # planchers appliqués
    strict = _rempli()
    strict["criteres"] = {"trades_fermes_minimum": 500}
    assert not socle.verifier(_ecrire(tmp_path, strict)).rempli            # 420 < 500 : plus strict


def test_perfect_results_are_not_enough_without_the_owner_authorization(tmp_path):
    """Le passage en réel n'est jamais automatique (CRITERES_ESSAI_A_BLANC, section 5)."""
    d = _rempli()
    d["autorisation"] = {"reel_autorise": False, "autorise_le": ""}
    assert "autorisation" in socle.verifier(_ecrire(tmp_path, d)).raison
    d["autorisation"] = {"reel_autorise": True, "autorise_le": "bientôt"}
    assert not socle.verifier(_ecrire(tmp_path, d)).rempli


def test_the_robot_has_no_code_able_to_write_the_socle():
    source = inspect.getsource(socle)
    for interdit in ("write_text", "write_bytes", ".write(", "open(", "unlink", "rename", "chmod",
                     "shutil", "os.remove"):
        assert interdit not in source, f"le module du socle ne doit jamais écrire ({interdit})"


def test_the_production_compose_mounts_the_socle_read_only():
    compose = yaml.safe_load(Path("docker-compose.prod.yml").read_text(encoding="utf-8"))
    assert "/opt/tradebot/socle:/app/socle:ro" in compose["services"]["tradebot"]["volumes"]
    assert load_settings("config/config.yaml", env={}).engine.socle_path == \
        "/app/socle/socle_reel.yaml"


# --- le moteur, en réel -----------------------------------------------------------------------------

def _live(tmp_path, chemin_socle, *, autonome=True, admissible=False):
    """Moteur en mode RÉEL sur le faux broker ; l'admissibilité V3 est neutralisée pour isoler
    le socle (elle a ses propres tests)."""
    settings = SETTINGS.model_copy(update={
        "mode": "live",
        "engine": SETTINGS.engine.model_copy(update={
            "socle_path": str(chemin_socle), "require_admissible": admissible, "socle_requis": True,
            "owner_validation": not autonome})})
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_live.db", "live")
    alertes: list[tuple[str, str]] = []
    moteur = Engine(settings, journal, connectors={"binance": lambda: broker},
                    alert=lambda niveau, message: alertes.append((niveau, message)),
                    clock=lambda: float(broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1]))
    # la validation historique sur 12 mois (autre garde-fou du réel, mode autonome) est « OK »
    # partout : le socle reste ainsi la seule cause de refus des tests ci-dessous
    validation = tmp_path / "validation.json"
    validation.write_text(json.dumps({m.symbol: "OK" for m in settings.markets}),
                          encoding="utf-8")
    moteur.validation_path = validation
    return moteur, broker, journal, alertes


def _jouer(moteur, broker, cycles=500):
    for _ in range(cycles):
        moteur.cycle()
        broker.i += 1


def _jusqu_a_une_position(moteur, broker, journal, maximum=590):
    """Fait avancer le scénario jusqu'à ce qu'une position soit réellement ouverte."""
    for _ in range(maximum):
        moteur.cycle()
        broker.i += 1
        if journal.open_positions():
            return
    raise AssertionError("le scénario doit ouvrir au moins une position")


def test_signal_path_with_the_autonomous_button_is_blocked_when_the_socle_is_not_filled(tmp_path):
    moteur, broker, journal, alertes = _live(tmp_path, tmp_path / "absent.yaml", autonome=True)
    assert moteur.autonomous()
    _jouer(moteur, broker)
    assert broker.open_calls == []                      # aucun ordre, malgré 500 bougies
    assert not journal.open_positions()
    assert any("ENTRÉES RÉELLES BLOQUÉES" in m and "socle" in m for _n, m in alertes)
    refus = [d for d in journal._read("SELECT * FROM decisions") if d["blocked"]]
    assert refus and any("verrou socle" in d["reason"] for d in refus)   # journalisé


def test_the_same_scenario_opens_positions_when_the_socle_is_filled(tmp_path):
    """Contrôle : le verrou est bien la SEULE différence (sinon le test précédent ne prouve rien)."""
    moteur, broker, journal, alertes = _live(tmp_path, _ecrire(tmp_path, _rempli()))
    _jouer(moteur, broker)
    assert broker.open_calls, "avec un socle rempli, les entrées doivent passer"
    assert any("Entrées réelles AUTORISÉES" in m for _n, m in alertes)


def test_every_entry_path_is_blocked(tmp_path):
    moteur, broker, _j, _a = _live(tmp_path, tmp_path / "absent.yaml", autonome=False)
    # 1. contrôle central, signal et proposition validée
    assert "verrou socle" in moteur._engine_checks("BTCUSDT", "binance")
    # 2. ouverture forcée : le contrôle central s'applique aussi, malgré la dérogation
    assert "verrou socle" in moteur._engine_checks("BTCUSDT", "binance", forced=True)
    # 3. /ouvrir et bouton du tableau de bord : refus immédiat et clair
    reponse = moteur.request_forced_open("BTCUSDT", "buy")
    assert reponse.startswith("Refusé") and "socle" in reponse
    assert moteur._requests == []
    # 4. proposition validée par le propriétaire
    proposition = {"id": "P1", "market": "BTCUSDT", "platform": "binance", "side": "buy",
                   "entry": 100.0, "stop": 95.0, "target": 110.0, "qty": 1.0, "risk": 5.0,
                   "reason": "test", "candle_ts": 1, "warning": "", "expires": 10**12}
    moteur.control["proposals"] = [proposition]
    moteur.equity["binance"] = 10_000.0
    moteur._equity_ts["binance"] = moteur._clock()
    moteur._apply_proposal("P1")
    assert broker.open_calls == []
    # 5. dernier contrôle, directement avant l'ordre
    class _Sig:
        side, entry, stop, target, reason = "buy", 100.0, 95.0, 110.0, "test"
    marche = next(m for m in moteur.settings.markets if m.symbol == "BTCUSDT")
    moteur._open_signal(marche, broker, _Sig, 1.0, 1)
    moteur._forced_open("BTCUSDT", "buy")
    assert broker.open_calls == []


def test_a_pair_not_admitted_by_the_v3_pipeline_cannot_enter_by_any_path(tmp_path):
    """Étape 2, point 1 : socle rempli, mais couple non admis (aucun rapport du pipeline V3)
    = aucune entrée, ouverture forcée comprise."""
    moteur, broker, _j, _a = _live(tmp_path, _ecrire(tmp_path, _rempli()), admissible=True)
    moteur.pipeline_path = tmp_path / "pipeline_absent.json"
    for forcee in (False, True):
        assert "non admissible" in moteur._engine_checks("BTCUSDT", "binance", forced=forcee)
    assert moteur.request_forced_open("BTCUSDT", "buy").startswith("Refusé")
    _jouer(moteur, broker)
    assert broker.open_calls == []
    assert any(v["verrou"].startswith("admissibilité") for v in moteur.verrous())


def test_a_forced_open_cannot_override_the_lock_in_real_mode(tmp_path):
    """Avant l'étape 2, l'ouverture forcée levait les pauses manuelles : plus en réel verrouillé."""
    moteur, broker, _j, alertes = _live(tmp_path, tmp_path / "absent.yaml")
    moteur.cycle()
    moteur._forced_open("BTCUSDT", "buy")
    assert broker.open_calls == []
    assert any("ouverture forcée refusée" in m for _n, m in alertes)


def test_existing_positions_are_still_managed_while_entries_are_locked(tmp_path):
    moteur, broker, journal, _a = _live(tmp_path, _ecrire(tmp_path, _rempli()))
    _jusqu_a_une_position(moteur, broker, journal)    # une position s'ouvre
    verrouille = _ecrire(tmp_path, _variante(lambda d: d["autorisation"].update(
        reel_autorise=False)))
    moteur.settings = moteur.settings.model_copy(update={
        "engine": moteur.settings.engine.model_copy(update={"socle_path": str(verrouille)})})
    ouvertes = len(broker.open_calls)
    broker.lose_stops(1.0)                            # la plateforme « perd » tous les stops
    _jouer(moteur, broker, 5)
    assert len(broker.open_calls) == ouvertes         # aucune nouvelle entrée…
    assert all(p["protected"] for p in broker.positions())   # …mais les stops sont reposés


def test_loss_limit_blocks_entries_and_warns_once(tmp_path):
    chemin = _ecrire(tmp_path, _rempli())
    moteur, broker, journal, alertes = _live(tmp_path, chemin)
    assert moteur._real_lock() is None
    journal.save_trade("p1", "binance", "BTCUSDT", "buy", 1.0, 100.0, 94.0, -6.0, 0.1)
    assert moteur._real_lock() is None                # 6 $ < 10 $
    journal.save_trade("p2", "binance", "ETHUSDT", "buy", 1.0, 100.0, 95.0, -4.5, 0.1)
    verrou = moteur._real_lock()
    assert verrou and "limite de perte" in verrou and "10.50" in verrou
    moteur._announce_locks()
    moteur._announce_locks()
    messages = [m for _n, m in alertes if "limite de perte" in m]
    assert len(messages) == 1                         # une seule alerte, pas une par cycle


def test_losses_before_the_real_start_date_are_ignored(tmp_path):
    d = _rempli()
    d["limite_perte"]["reel_depuis"] = "2100-01-01"   # le réel « commence » après tous les trades
    moteur, _b, journal, _a = _live(tmp_path, _ecrire(tmp_path, d))
    journal.save_trade("p1", "binance", "BTCUSDT", "buy", 1.0, 100.0, 50.0, -50.0, 0.1)
    assert moteur._real_lock() is None


def test_unreadable_real_start_date_blocks_instead_of_crashing(tmp_path):
    """Non-régression (CI du 22/12 : ruff S101) : plus d'assert ; date illisible = entrées bloquées."""
    chemin = _ecrire(tmp_path, _rempli())
    moteur, _b, _j, _a = _live(tmp_path, chemin)
    verdict = socle.verifier(str(chemin))
    assert verdict.socle is not None
    # model_copy ne revalide pas : simule une date devenue illisible après la lecture
    limite = verdict.socle.limite_perte.model_copy(update={"reel_depuis": "pas-une-date"})
    verdict = dataclasses.replace(
        verdict, socle=verdict.socle.model_copy(update={"limite_perte": limite}))
    assert verdict.socle is not None
    assert socle.debut_du_reel_ts(verdict.socle) is None
    original = socle.verifier
    socle.verifier = lambda _p: verdict
    try:
        verrou = moteur._real_lock()
    finally:
        socle.verifier = original
    assert verrou and "date de début du réel illisible" in verrou


# --- décision du propriétaire du 22 déc. : le réel n'exige plus le socle, la perte reste limitée ---

def _sans_socle(tmp_path, **cfg):
    moteur, broker, journal, alertes = _live(tmp_path, tmp_path / "absent.yaml")
    engine = moteur.settings.engine.model_copy(update={"socle_requis": False, **cfg})
    moteur.settings = moteur.settings.model_copy(update={"engine": engine})
    return moteur, broker, journal, alertes


def test_owner_decision_real_entries_open_without_the_socle(tmp_path):
    moteur, broker, _j, _a = _sans_socle(tmp_path, reel_depuis="2026-12-22")
    assert moteur._real_lock() is None
    _jouer(moteur, broker)
    assert broker.open_calls                       # le robot ouvre bien des positions en réel


def test_owner_decision_loss_limit_from_config_still_blocks(tmp_path):
    moteur, _b, journal, _a = _sans_socle(tmp_path, perte_totale_max_usd=10.0,
                                          reel_depuis="2000-01-01")
    journal.save_trade("p1", "binance", "BTCUSDT", "buy", 1.0, 100.0, 94.0, -6.0, 0.1)
    assert moteur._real_lock() is None             # 6 $ < 10 $
    journal.save_trade("p2", "binance", "ETHUSDT", "buy", 1.0, 100.0, 95.0, -4.5, 0.1)
    verrou = moteur._real_lock()
    assert verrou and "limite de perte" in verrou  # 10,5 $ >= 10 $ : plus d'entrée


def test_owner_decision_tout_arreter_still_blocks(tmp_path):
    moteur, broker, _j, _a = _sans_socle(tmp_path, reel_depuis="2026-12-22")
    moteur.stop_all_entries("test")
    _jouer(moteur, broker, cycles=200)
    assert broker.open_calls == []


def test_owner_decision_is_in_config_yaml():
    cfg = load_settings("config/config.yaml", env={}).engine
    assert cfg.socle_requis is False and cfg.require_admissible is False
    assert cfg.perte_totale_max_usd == 10 and cfg.reel_depuis == "2026-12-22"


def test_invalid_real_start_date_in_config_is_refused():
    with pytest.raises(Exception, match="reel_depuis"):
        SETTINGS.engine.__class__.model_validate(
            {**SETTINGS.engine.model_dump(), "reel_depuis": "2026-13-45"})


def test_why_not_trading_reports_manual_mode_locks_and_ready_state(tmp_path):
    """26 déc. : le tableau de bord doit dire pourquoi le robot ne trade pas, et seulement s'il y a une cause."""
    moteur, _b, _j, _a = _sans_socle(tmp_path, reel_depuis="2026-12-22")
    moteur.equity["binance"] = 48.42
    p = moteur.pourquoi()
    assert p["peut_trader"] is True and "attend un signal" in p["items"][0]["titre"]
    moteur.control["autonomous"] = False
    moteur.settings = moteur.settings.model_copy(update={
        "engine": moteur.settings.engine.model_copy(update={"owner_validation": True})})
    assert any(i["titre"] == "Mode autonome éteint" for i in moteur.pourquoi()["items"])
    moteur.stop_all_entries("test")
    p = moteur.pourquoi()
    assert p["peut_trader"] is False
    assert any("tout arrêté" in i["detail"] or "Verrou" in i["titre"] or "Robot" in i["titre"]
               for i in p["items"])


def test_demo_mode_is_unchanged(tmp_path):
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    moteur = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                    alert=lambda *_: None,
                    clock=lambda: float(broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1]))
    assert moteur._real_lock() is None and moteur.verrous() == []
    _jouer(moteur, broker)
    assert broker.open_calls                          # le démo trade comme avant


# --- /tout_arreter ---------------------------------------------------------------------------------

def test_stop_everything_blocks_all_entries_without_closing_anything(tmp_path):
    # comme en production : validation du propriétaire exigée, mode autonome = le bouton
    moteur, broker, journal, _a = _live(tmp_path, _ecrire(tmp_path, _rempli()), autonome=False)
    moteur.control["autonomous"] = True
    assert moteur.autonomous()
    _jusqu_a_une_position(moteur, broker, journal)
    avant = len(journal.open_positions())
    commandes = Commands(moteur, OWNER)
    reponse = commandes.handle(OWNER, "/tout_arreter")[0]
    assert "TOUT ARRÊTÉ" in reponse and "rien n'est fermé" in reponse
    assert not moteur.autonomous() and moteur.control["proposals"] == []
    assert "tout arrêté" in moteur._entry_lock()
    assert "tout arrêté" in moteur._engine_checks("BTCUSDT", "binance", forced=True)
    assert moteur.request_forced_open("BTCUSDT", "buy").startswith("Refusé")
    ouvertures = len(broker.open_calls)
    _jouer(moteur, broker, 50)
    assert len(broker.open_calls) == ouvertures       # plus aucune entrée…
    assert len(journal.open_positions()) <= avant     # …et aucune fermeture forcée par la commande
    assert not moteur.control["emergency"]
    # relancé seulement par /reprendre ; le bouton autonome reste à rallumer à la main
    commandes.handle(OWNER, "/reprendre")
    assert moteur._entry_lock() is None and not moteur.autonomous()


def test_stop_everything_survives_a_restart(tmp_path):
    moteur, broker, journal, _a = _live(tmp_path, _ecrire(tmp_path, _rempli()))
    moteur.stop_all_entries("test")
    relu = Engine(moteur.settings, journal, connectors={"binance": lambda: broker},
                  alert=lambda *_: None, clock=moteur._clock)
    assert relu.control["halt"] == "test" and "tout arrêté" in relu._entry_lock()


def test_stop_everything_also_works_in_demo(tmp_path):
    broker = FakeBroker(DATA)
    journal = Journal(tmp_path / "tradebot_demo.db", "demo")
    moteur = Engine(SETTINGS, journal, connectors={"binance": lambda: broker},
                    alert=lambda *_: None,
                    clock=lambda: float(broker.data["BTCUSDT"]["close_ts"].iloc[broker.i - 1]))
    moteur.stop_all_entries("test")
    _jouer(moteur, broker, 300)
    assert broker.open_calls == []


# --- visibilité -------------------------------------------------------------------------------------

def test_the_lock_is_explained_in_statut_and_health(tmp_path):
    from fastapi.testclient import TestClient

    from tradebot.interfaces import dashboard

    moteur, _b, _j, _a = _live(tmp_path, tmp_path / "absent.yaml", admissible=True)
    texte = reports.status_message(moteur)
    assert "ENTRÉES RÉELLES BLOQUÉES" in texte and "socle" in texte
    assert "admissibilité" in texte and "positions ouvertes restent gérées" in texte
    dashboard.configure_health(lambda: moteur.now(), 300, clock=moteur.now,
                               locks=lambda: [v["verrou"] for v in moteur.verrous()])
    corps = TestClient(dashboard.app).get("/health").json()
    assert corps["entrees_reelles"] == "bloquées" and "socle" in corps["verrous"]
    assert "absent" not in str(corps)                 # /health est public : pas de détail
    dashboard.configure_health(None, 300)


def test_statut_says_so_when_the_socle_is_filled(tmp_path):
    moteur, _b, _j, _a = _live(tmp_path, _ecrire(tmp_path, _rempli()))
    assert "Entrées réelles : autorisées" in reports.status_message(moteur)


def test_empty_capital_platform_does_not_block_when_binance_has_capital(tmp_path):
    """28 déc. : seul Binance est alimenté. Capital.com à 0 $ ne doit pas faire dire « le robot ne
    trade pas » alors que Binance a du capital (règle 5 : une plateforme vide ne gêne pas les autres)."""
    moteur, _b, _j, _a = _sans_socle(tmp_path, reel_depuis="2026-12-22")
    moteur.brokers["binance"] = moteur.brokers.get("binance") or object()
    moteur.brokers["capital"] = object()
    moteur.equity["binance"] = 48.42
    p = moteur.pourquoi()
    capital = [i for i in p["items"] if "Capital.com" in i["titre"]]
    assert capital and capital[0]["niveau"] == "attention"
    assert "Binance" in capital[0]["detail"] and "n'empêche pas" in capital[0]["detail"]
    assert p["peut_trader"] is True
    # sans aucun capital nulle part, la même situation reste bloquante
    moteur.equity.pop("binance")
    p = moteur.pourquoi()
    assert p["peut_trader"] is False
    assert all(i["niveau"] == "bloquant" for i in p["items"] if "aucun capital lu" in i["titre"])
