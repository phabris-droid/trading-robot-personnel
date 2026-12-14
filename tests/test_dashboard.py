"""Tableau de bord (CDC §7, §8) : authentification, essais ratés limités, origine contrôlée."""
import pytest
from fastapi.testclient import TestClient

from tradebot.interfaces import dashboard
from tradebot.interfaces.dashboard import app, configure

GOOD = ("admin", "mot-de-passe-solide")


@pytest.fixture
def clock():
    return {"now": 1000.0}


@pytest.fixture
def client(clock):
    configure(*GOOD, mode="demo", clock=lambda: clock["now"])
    yield TestClient(app)
    configure("", "")


def test_health_stays_public(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_pages_require_credentials(client):
    r = client.get("/")
    assert r.status_code == 401 and "www-authenticate" not in r.headers
    assert client.get("/api/status").status_code == 401


def test_good_credentials_open_the_dashboard(client):
    assert client.get("/", auth=GOOD).status_code == 200
    assert client.get("/api/status", auth=GOOD).json() == {"mode": "demo"}


def test_failed_attempts_are_limited_per_address_with_growing_delay(client, clock):
    """S1 : après un échec, l'adresse attend 1 s, puis 2 s… ; pendant l'attente rien n'est
    évalué, pas même le bon mot de passe (une rafale d'essais ne sert à rien)."""
    assert client.get("/", auth=("admin", "faux")).status_code == 401
    assert client.get("/", auth=("admin", "faux2")).status_code == 429   # < 1 s plus tard
    assert client.get("/", auth=GOOD).status_code == 429                 # jamais évalué
    clock["now"] += 1.0
    assert client.get("/", auth=("admin", "faux3")).status_code == 401
    clock["now"] += 1.0
    assert client.get("/", auth=GOOD).status_code == 429                 # attente de 2 s
    clock["now"] += 1.0
    assert client.get("/", auth=GOOD).status_code == 200                 # puis remis à zéro
    assert client.get("/", auth=("admin", "faux4")).status_code == 401


def test_owner_from_another_address_passes_during_an_attack(client, clock):
    """S1 : l'attaque d'une adresse ne bloque jamais le propriétaire ailleurs."""
    attacker = TestClient(app, client=("203.0.113.9", 4444))
    owner = TestClient(app, client=("198.51.100.7", 5555))
    for _ in range(5):
        attacker.get("/", auth=("admin", "faux"))
    assert attacker.get("/", auth=GOOD).status_code == 429
    assert owner.get("/", auth=GOOD).status_code == 200


def test_client_address_behind_the_local_proxy_comes_from_x_forwarded_for(client, clock):
    configure(*GOOD, mode="demo", clock=lambda: clock["now"], behind_proxy=True)   # serveur
    via_proxy = TestClient(app, client=("172.18.0.1", 4444))
    direct = TestClient(app, client=("93.184.216.34", 4444))      # adresse publique
    via_proxy.get("/", auth=("admin", "faux"), headers={"X-Forwarded-For": "203.0.113.50"})
    assert via_proxy.get("/", auth=GOOD,
                         headers={"X-Forwarded-For": "198.51.100.7"}).status_code == 200
    # une adresse publique ne peut pas choisir son adresse avec X-Forwarded-For
    direct.get("/", auth=("admin", "faux"), headers={"X-Forwarded-For": "1.2.3.4"})
    assert direct.get("/", auth=GOOD, headers={"X-Forwarded-For": "5.6.7.8"}).status_code == 429


def test_wrong_user_with_right_password_is_refused(client):
    assert client.get("/", auth=("root", GOOD[1])).status_code == 401


def test_no_password_configured_refuses_everything_but_health(clock):
    configure("admin", "", clock=lambda: clock["now"])
    c = TestClient(app)
    assert c.get("/", auth=("admin", "")).status_code == 503
    assert c.get("/health").status_code == 200


def test_foreign_origin_is_refused_for_modifying_requests(client):
    r = client.post("/api/status", auth=GOOD, headers={"Origin": "https://pirate.example"})
    assert r.status_code == 403
    same = client.post("/api/status", auth=GOOD, headers={"Origin": "http://testserver"})
    assert same.status_code != 403                                     # méthode non prévue


def test_constant_time_comparison_is_used():
    import inspect

    assert "compare_digest" in inspect.getsource(dashboard._credentials_ok)


# --- /health suit le battement de cœur du moteur --------------------------------------------

@pytest.fixture
def health(clock):
    beat = {"last": None}
    dashboard.configure_health(lambda: beat["last"], 300, clock=lambda: clock["now"])
    yield beat
    dashboard.configure_health(None, 0)


def test_health_ok_during_startup_grace(health, clock):
    c = TestClient(app)
    assert c.get("/health").json() == {"status": "démarrage"}
    clock["now"] += 301
    assert c.get("/health").status_code == 503          # jamais un seul cycle


def test_health_ok_while_engine_cycles(health, clock):
    c = TestClient(app)
    health["last"] = clock["now"] - 60
    r = c.get("/health")
    assert r.status_code == 200 and r.json()["last_cycle_age_s"] == 60


def test_health_fails_when_engine_is_stuck(health, clock):
    c = TestClient(app)
    health["last"] = clock["now"] - 301
    r = c.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "bloqué"


# --- audit sécurité n° 10 et 11 -------------------------------------------------------------------

def test_security_headers_forbid_framing_and_caching(client):
    r = client.get("/", auth=GOOD)
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("ctype", ["application/x-www-form-urlencoded", "multipart/form-data",
                                   "text/plain"])
def test_form_posts_without_origin_are_refused(client, ctype):
    """Formulaire d'un autre site sans Origin ni Referer : jamais accepté."""
    r = client.post("/api/status", auth=GOOD, content=b"confirmer=1",
                    headers={"Content-Type": ctype})
    assert r.status_code == 403


def test_json_post_from_the_page_is_accepted(client):
    r = client.post("/api/status", auth=GOOD, json={},
                    headers={"Origin": "http://testserver"})
    assert r.status_code != 403


def test_short_password_never_opens_the_dashboard_even_in_demo(clock):
    """Audit sécurité n° 7 : 12 caractères minimum, démo comprise."""
    configure("admin", "court", mode="demo", clock=lambda: clock["now"])
    try:
        r = TestClient(app).get("/", auth=("admin", "court"))
        assert r.status_code == 503 and "12" in r.json()["detail"]
    finally:
        configure("", "")


def test_ipv6_attackers_are_limited_per_64_block_and_memory_never_resets_all(client, clock,
                                                                            monkeypatch):
    """Audit sécurité du 18 nov. : rotation d'adresses IPv6 inutile ; mémoire bornée sans
    jamais effacer tous les blocages d'un coup."""
    a1 = TestClient(app, client=("2001:db8:1:2::10", 4444))
    a2 = TestClient(app, client=("2001:db8:1:2::99", 4444))   # même /64
    a1.get("/", auth=("admin", "faux"))
    assert a2.get("/", auth=GOOD).status_code == 429
    monkeypatch.setattr(dashboard, "MAX_TRACKED_IPS", 3)
    for i in range(5):
        TestClient(app, client=(f"93.184.216.{i + 1}", 4444)).get("/", auth=("admin", "x"))
    assert len(dashboard._auth.failures) == 3
    assert "93.184.216.5" in dashboard._auth.failures             # les plus récentes restent


def test_capital_curve_never_shows_a_fake_gain_while_a_platform_is_missing():
    """Vu sur le tableau de bord le 23 nov. : 1er point = Binance seul (5 000), puis
    Binance + Capital.com (6 000) -> « +20 % » affiché alors que rien n'avait bougé."""
    class J:
        def equity_points(self, since):
            return [{"ts": 10, "platform": "binance", "value": 5000.0},
                    {"ts": 11, "platform": "capital", "value": 1000.0},
                    {"ts": 70, "platform": "binance", "value": 4999.0}]

    points = dashboard._curve(J(), 100)
    assert [p["value"] for p in points] == [6000.0, 5999.0]


def test_capital_curve_ends_with_the_live_capital():
    """23 nov. : la courbe réagit à chaque rafraîchissement (point en direct ajouté), sans
    rien écrire dans le journal."""
    points = [{"ts": 10, "value": 6000.0}]
    live = dashboard._live_curve(points, {"binance": 4990.0, "capital": 1003.5}, 400)
    assert live == [{"ts": 10, "value": 6000.0}, {"ts": 400, "value": 5993.5}]
    assert points == [{"ts": 10, "value": 6000.0}]                # journal inchangé
    assert dashboard._live_curve([], {"binance": 1.0}, 400) == []   # pas de courbe incomplète


def test_forged_x_forwarded_for_is_ignored_without_the_server_proxy(client, clock):
    """Audit sécurité du 30 nov. : sur le PC (aucun proxy), un programme local changeait
    d'adresse fictive à chaque essai via X-Forwarded-For : aucune attente imposée."""
    local = TestClient(app, client=("127.0.0.1", 4444))
    local.get("/", auth=("admin", "faux"), headers={"X-Forwarded-For": "1.1.1.1"})
    r = local.get("/", auth=("admin", "faux2"), headers={"X-Forwarded-For": "2.2.2.2"})
    assert r.status_code == 429                       # même adresse réelle : attente imposée


NEW = "un-autre-mot-de-passe-long"
BROWSER = {"Sec-Fetch-Site": "same-origin", "Accept": "text/html"}


def _login(c, password):
    return c.post("/api/connexion", json={"identifiant": GOOD[0], "mot_de_passe": password})


def test_browser_goes_through_the_login_page_and_can_log_out(clock):
    configure(*GOOD)
    c = TestClient(app)
    r = c.get("/", headers=BROWSER, auth=GOOD, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/connexion"
    assert c.get("/connexion").status_code == 200
    r = _login(c, GOOD[1])
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/", headers=BROWSER).status_code == 200
    c.post("/api/deconnexion", json={})
    assert c.get("/api/status", headers=BROWSER).status_code == 401


def test_password_change_needs_the_old_one_and_replaces_it(tmp_path, clock):
    store = tmp_path / "mdp.json"
    configure(*GOOD, clock=lambda: clock["now"], store=store)
    other, c = TestClient(app), TestClient(app)
    assert _login(other, GOOD[1]).status_code == 200
    body = {"identifiant": GOOD[0], "mot_de_passe": "faux-mot-de-passe", "nouveau": NEW}
    assert c.post("/api/mot-de-passe", json=body).status_code == 401
    assert not store.exists()
    clock["now"] += 2
    short = body | {"mot_de_passe": GOOD[1], "nouveau": "court"}
    assert c.post("/api/mot-de-passe", json=short).status_code == 400
    assert c.post("/api/mot-de-passe", json=short | {"nouveau": NEW}).status_code == 200
    assert NEW not in store.read_text(encoding="utf-8")          # jamais en clair
    assert c.get("/api/status").status_code == 200               # reste connecté
    assert other.get("/api/status").status_code == 401           # les autres sont déconnectés
    assert _login(TestClient(app), NEW).status_code == 200
    assert _login(TestClient(app), GOOD[1]).status_code == 401


def test_damaged_password_file_refuses_everything(tmp_path, clock):
    store = tmp_path / "mdp.json"
    store.write_text("abîmé", encoding="utf-8")
    configure(*GOOD, store=store)
    assert _login(TestClient(app), GOOD[1]).status_code == 401


def test_session_expires(clock):
    configure(*GOOD, clock=lambda: clock["now"])
    c = TestClient(app)
    assert _login(c, GOOD[1]).status_code == 200
    clock["now"] += 12 * 3600 + 1
    assert c.get("/api/status").status_code == 401


def test_login_page_has_no_external_resource():
    page = (dashboard.STATIC / "connexion.html").read_text(encoding="utf-8")
    assert "http://" not in page and "https://" not in page
