"""Tableau de bord web (CDC §7, §8) — FastAPI.
Badge DÉMO (vert) / RÉEL (rouge), statut, capital, courbe, positions, 50 derniers trades,
P&L, journal d'événements ; boutons Pause / Reprendre / ARRÊT D'URGENCE avec confirmation
(contenu complet à l'étape 8).

Sécurité (CDC §8) :
- page de connexion et session (cookie HttpOnly, 12 h) ; le propriétaire peut changer le mot
  de passe (empreinte scrypt dans data/, sinon celui du .env) ; l'authentification Basic
  reste admise pour les scripts seulement, jamais depuis un navigateur ;
- anti-force-brute PAR ADRESSE IP (décision S1) : après un échec, cette adresse attend 1 s,
  puis 2, 4… jusqu'à 5 min, et pendant l'attente AUCUN essai n'est évalué (même le bon mot
  de passe) ; une autre adresse (le propriétaire) n'est jamais bloquée ;
- sans DASHBOARD_PASSWORD, tout est refusé sauf /health ;
- requête modifiante venant d'une autre origine : refusée ;
- /health reste public (contrôle de santé Docker). Aucune ressource externe.
"""
from __future__ import annotations

import hmac
import ipaddress
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from tradebot.interfaces import acces

STATIC = Path(__file__).parent / "static"
COOKIE = "tradebot_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
FAILED_LOGIN_INTERVAL_S = 1.0
MAX_LOCKOUT_S = 300.0             # attente maximale après une série d'échecs (S1)
MAX_TRACKED_IPS = 10_000
MIN_PASSWORD_LEN = 12            # S7 : comme pour le mode réel (CDC §8)
# sécurité n° 10 : jamais affiché dans un cadre d'un autre site (clickjacking), aucune
# ressource externe, réponses jamais mises en cache
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                               "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

app = FastAPI(title="tradebot", docs_url=None, redoc_url=None, openapi_url=None)
_basic = HTTPBasic(auto_error=False)


class _AuthState:
    def __init__(self) -> None:
        self.user = ""
        self.password = ""
        self.mode = "demo"
        self.clock: Callable[[], float] = time.monotonic
        self.failures: dict[str, tuple[int, float]] = {}   # IP -> (échecs, bloquée jusqu'à)
        self.behind_proxy = False     # X-Forwarded-For lu seulement derrière Caddy (serveur)
        self.lock = threading.Lock()
        self.store: Path | None = None   # empreinte du mot de passe choisi
        self.sessions = acces.Sessions(lambda: self.clock())


_auth = _AuthState()


def configure(user: str, password: str, mode: str = "demo",
              clock: Callable[[], float] = time.monotonic, behind_proxy: bool = False,
              store: Path | None = None) -> None:
    """Appelé au démarrage avec DASHBOARD_USER / DASHBOARD_PASSWORD (jamais journalisés).
    `behind_proxy` : vrai seulement derrière le proxy HTTPS du serveur (TRADEBOT_BEHIND_PROXY=1
    dans docker-compose.prod.yml)."""
    _auth.user, _auth.password, _auth.mode, _auth.clock = user or "", password or "", mode, clock
    _auth.behind_proxy = behind_proxy
    _auth.failures = {}
    _auth.store = store
    _auth.sessions.close_all()


def client_ip(request: Request) -> str:
    """Adresse du client. Derrière le proxy local (Caddy, réseau Docker ou 127.0.0.1), la
    dernière adresse de X-Forwarded-For (ajoutée par le proxy) ; sinon l'adresse vue."""
    peer = request.client.host if request.client else ""
    # audit sécurité du 30 nov. : sur le PC (aucun proxy), n'importe quel programme local
    # pouvait changer d'adresse fictive à chaque essai via X-Forwarded-For et contourner la
    # limite d'essais. L'en-tête n'est lu que derrière le proxy du serveur (behind_proxy).
    try:
        trusted = _auth.behind_proxy and (ipaddress.ip_address(peer).is_private
                                          or ipaddress.ip_address(peer).is_loopback)
    except ValueError:
        trusted = False
    forwarded = request.headers.get("x-forwarded-for", "")
    if trusted and forwarded:
        return forwarded.split(",")[-1].strip() or peer
    return peer


def limit_key(ip: str) -> str:
    """Clé de la limite d'essais : l'adresse IPv4, ou le bloc /64 en IPv6 (un attaquant y
    dispose de milliards d'adresses : audit du 18 nov.)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return ip


def _custom_password() -> bool:
    return _auth.store is not None and _auth.store.exists()


def _ensure_enabled() -> None:
    if _custom_password():
        return
    if not _auth.password:
        raise HTTPException(503, "tableau de bord désactivé : DASHBOARD_PASSWORD absent")
    if len(_auth.password) < MIN_PASSWORD_LEN:
        # S7 : même en démo, un mot de passe court n'ouvre jamais le tableau de bord
        raise HTTPException(503, f"tableau de bord désactivé : DASHBOARD_PASSWORD de moins de "
                                 f"{MIN_PASSWORD_LEN} caractères")


def _credentials_ok(request: Request, user: str, password: str) -> None:
    """Vérifie un essai, avec l'attente anti-force-brute par adresse."""
    ip = limit_key(client_ip(request))
    with _auth.lock:
        count, until = _auth.failures.get(ip, (0, float("-inf")))
        wait = until - _auth.clock()
    if wait > 0:
        # S1 : pendant l'attente, rien n'est évalué : une rafale d'essais est inutile
        raise HTTPException(429, f"trop d'essais : réessayer dans {math.ceil(wait)} s",
                            headers={"Retry-After": str(math.ceil(wait))})
    # comparaison à temps constant des deux champs, toujours évalués
    ok_user = hmac.compare_digest(user.encode(), _auth.user.encode())
    if len(password) > acces.MAX_PASSWORD_LEN and _custom_password():
        ok_pass = False
    elif _custom_password() and _auth.store is not None:
        ok_pass = acces.matches_saved(_auth.store, password)
    else:
        ok_pass = hmac.compare_digest(password.encode(), _auth.password.encode())
    if ok_user and ok_pass:
        with _auth.lock:
            _auth.failures.pop(ip, None)
        return
    with _auth.lock:
        delay = min(FAILED_LOGIN_INTERVAL_S * 2 ** count, MAX_LOCKOUT_S)
        _auth.failures.pop(ip, None)                       # replacée en dernier (la plus récente)
        _auth.failures[ip] = (count + 1, _auth.clock() + delay)
        while len(_auth.failures) > MAX_TRACKED_IPS:       # mémoire bornée : les plus anciennes
            _auth.failures.pop(next(iter(_auth.failures)))  # partent, jamais tout d'un coup
    raise HTTPException(401, "identifiant ou mot de passe incorrect")


def require_auth(request: Request,
                 creds: HTTPBasicCredentials | None = Depends(_basic)) -> str:
    _ensure_enabled()
    if _auth.sessions.valid(request.cookies.get(COOKIE, "")):
        return _auth.user
    # un navigateur envoie toujours Sec-Fetch-Site : il passe par la page de connexion (sinon
    # un mot de passe Basic gardé en mémoire rendrait « Déconnexion » sans effet)
    if creds is None or "sec-fetch-site" in request.headers:
        raise HTTPException(401, "identification requise")
    _credentials_ok(request, creds.username, creds.password)
    return creds.username


async def _login_body(request: Request) -> tuple[dict, str, str]:
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return body, str(body.get("identifiant", "")), str(body.get("mot_de_passe", ""))


def _start_session(response: JSONResponse) -> JSONResponse:
    response.set_cookie(COOKIE, _auth.sessions.open(), max_age=acces.SESSION_S, path="/",
                        httponly=True, samesite="strict", secure=_auth.behind_proxy)
    return response


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """Requête modifiante (POST, PUT, DELETE…) venant d'une autre origine : refusée."""
    if request.method not in SAFE_METHODS:
        origin = request.headers.get("origin") or request.headers.get("referer")
        host = request.headers.get("host", "")
        if origin and urlsplit(origin).netloc != host:
            return JSONResponse({"detail": "origine refusée"}, status_code=403)
        # sécurité n° 11 : sans Origin ni Referer, un formulaire d'un autre site pourrait
        # encore poster (le navigateur renvoie l'authentification Basic). Un formulaire envoie
        # toujours un Content-Type non JSON : seul le JSON (page du robot) est accepté
        ctype = request.headers.get("content-type", "")
        if ctype and not ctype.split(";")[0].strip().lower() == "application/json":
            return JSONResponse({"detail": "type de contenu refusé"}, status_code=403)
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():       # sécurité n° 10
        response.headers.setdefault(name, value)
    return response


class _HealthState:
    def __init__(self) -> None:
        self.source: Callable[[], float | None] | None = None   # horodatage du dernier cycle
        self.max_age_s = 0.0
        self.clock: Callable[[], float] = time.time
        self.started = time.time()
        self.locks: Callable[[], list[str]] | None = None   # noms des verrous du réel actifs


_health = _HealthState()


def configure_health(source: Callable[[], float | None] | None, max_age_s: float,
                     clock: Callable[[], float] = time.time,
                     locks: Callable[[], list[str]] | None = None) -> None:
    """/health suit le battement de cœur du moteur : moteur bloqué = conteneur malade.
    `max_age_s` : âge maximal du dernier cycle (chien de garde, CDC §8 : 5 min)."""
    _health.source, _health.max_age_s, _health.clock = source, max_age_s, clock
    _health.locks = locks
    _health.started = clock()


@app.get("/health")
def health():
    """Public (contrôle de santé Docker et pipeline de mise en ligne)."""
    if _health.source is None:
        return {"status": "ok"}
    now, last = _health.clock(), _health.source()
    extra = _health_locks()
    if last is None:
        if now - _health.started <= _health.max_age_s:
            return {"status": "démarrage", **extra}
        return JSONResponse({"status": "bloqué", "detail": "aucun cycle du moteur", **extra},
                            status_code=503)
    age = now - last
    if age > _health.max_age_s:
        return JSONResponse({"status": "bloqué", "last_cycle_age_s": round(age), **extra},
                            status_code=503)
    return {"status": "ok", "last_cycle_age_s": round(age), **extra}


def _health_locks() -> dict:
    """22 déc. : /health dit si les entrées réelles sont bloquées, et par quel verrou. Public :
    seulement les NOMS des verrous, jamais les raisons détaillées (celles-ci : /statut)."""
    if _health.locks is None:
        return {}
    try:
        names = _health.locks()
    except Exception:  # noqa: BLE001 - /health ne doit jamais échouer à cause de cet ajout
        return {"entrees_reelles": "inconnu"}
    return {"entrees_reelles": "bloquées" if names else "autorisées", "verrous": list(names)}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, creds: HTTPBasicCredentials | None = Depends(_basic)):
    try:
        require_auth(request, creds)
    except HTTPException as exc:
        if exc.status_code == 401 and "text/html" in request.headers.get("accept", ""):
            return RedirectResponse("/connexion", status_code=303)
        raise
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


@app.get("/connexion", response_class=HTMLResponse)
def login_page() -> str:
    """Public : le formulaire ne montre rien du robot."""
    return (STATIC / "connexion.html").read_text(encoding="utf-8")


@app.post("/api/connexion")
async def login(request: Request):
    _ensure_enabled()
    _body, user, password = await _login_body(request)
    _credentials_ok(request, user, password)
    return _start_session(JSONResponse({"message": "connecté"}))


@app.post("/api/deconnexion")
def logout(request: Request):
    _auth.sessions.close(request.cookies.get(COOKIE, ""))
    response = JSONResponse({"message": "déconnecté"})
    response.delete_cookie(COOKIE, path="/")
    return response


@app.post("/api/mot-de-passe")
async def change_password(request: Request):
    """Changement par le propriétaire : l'ancien mot de passe est toujours exigé."""
    _ensure_enabled()
    body, user, password = await _login_body(request)
    _credentials_ok(request, user, password)
    new = body.get("nouveau")
    if not isinstance(new, str) or not MIN_PASSWORD_LEN <= len(new) <= acces.MAX_PASSWORD_LEN:
        raise HTTPException(400, f"nouveau mot de passe : {MIN_PASSWORD_LEN} à "
                                 f"{acces.MAX_PASSWORD_LEN} caractères")
    if new == password:
        raise HTTPException(400, "le nouveau mot de passe doit être différent de l'ancien")
    if _auth.store is None:
        raise HTTPException(503, "changement de mot de passe indisponible")
    acces.save_password(_auth.store, new)
    _auth.sessions.close_all()              # les autres appareils sont déconnectés
    engine = _engine_ref["engine"]
    if engine is not None:
        engine.alert("warning", "mot de passe du tableau de bord modifié")
    return _start_session(JSONResponse({"message": "mot de passe modifié"}))


@app.get("/api/status")
def status(_user: str = Depends(require_auth)) -> dict:
    return {"mode": _auth.mode}


# --- état du robot et actions (CDC §7) -------------------------------------------------------

_engine_ref: dict = {"engine": None}
CURVE_POINTS = 300


def configure_engine(engine) -> None:
    """Moteur exposé au tableau de bord (lecture + Pause / Reprendre / Arrêt d'urgence)."""
    _engine_ref["engine"] = engine


def _engine():
    engine = _engine_ref["engine"]
    if engine is None:
        raise HTTPException(503, "moteur non démarré")
    return engine


def _curve(journal, now: float) -> list[dict]:
    """Courbe du capital total sur 7 jours (dernière valeur de chaque plateforme cumulée),
    réduite à CURVE_POINTS points."""
    if journal is None:
        return []
    raw = journal.equity_points(now - 7 * 86_400)
    platforms = {p["platform"] for p in raw}
    last: dict[str, float] = {}
    points = []
    for p in raw:
        last[p["platform"]] = p["value"]
        # 23 nov. : tant qu'une plateforme n'a pas encore de valeur, le total est incomplet
        # (5 000 puis 6 000 affichait un faux gain de +20 %) : point non tracé
        if set(last) == platforms:
            points.append({"ts": p["ts"], "value": round(sum(last.values()), 2)})
    step = max(1, len(points) // CURVE_POINTS)
    return points[::step][-CURVE_POINTS:]


def _live_curve(points: list[dict], equity: dict, now: float) -> list[dict]:
    """23 nov. (demande du propriétaire) : la courbe suit le capital EN DIRECT — dernier point =
    capital confirmé du moment, toutes plateformes. Rien n'est enregistré : le journal garde
    un point toutes les equity_save_minutes (A7)."""
    if not points or not equity:
        return points
    return points + [{"ts": now, "value": round(sum(equity.values()), 2)}]


# Mesure du 22/12/2026 (docs/RAPPORT_PROJET_2026-12-22.md §10) : les six règles en service rejouées sur
# 62 mois de bougies d'1 h, frais compris. Texte FIXE et daté : à refaire si une règle change.
BILAN_REGLES = {
    "date": "22/12/2026",
    "lignes": [
        "Les 6 règles du robot ont toutes perdu sur 5 ans d'historique (facteur de profit de 0,71 à 0,98 ; "
        "il faut plus de 1 pour gagner), soit environ −20 $ par an sur 600 $.",
        "Plus le robot trade, plus il paie de frais : chaque trade coûte, et la règle de BTC en prend 12 par mois.",
        "Les agents spécialistes (revue trading et cybersécurité) rendent le robot plus sûr à modifier : "
        "ils ne changent ni ses règles ni son gain.",
        "Seul un résultat réel confirmé (400 trades, critères de docs/CRITERES_ESSAI_A_BLANC.md) prouvera un gain.",
    ],
}


@app.get("/api/state")
def state(_user: str = Depends(require_auth)) -> dict:
    from tradebot.interfaces.reports import pnl_summary

    e = _engine()
    now = e.now()
    journal = e.journal
    return {
        "mode": e.settings.mode, "statut": e.status(), "maintenant": now,
        "dernier_cycle": e.last_cycle_ts,
        "capital": {k: round(v, 2) for k, v in e.equity.items()},
        "capital_total": round(sum(e.equity.values()), 2),
        "portefeuilles": dict(e.wallets),
        "bougies": dict(e.chart),
        "cours": sorted(({"symbole": k, **v} for k, v in dict(e.ticker).items()),
                        key=lambda c: c["change_pct"], reverse=True),   # hausses en tête
        # 14 déc. (propriétaire) : une plateforme sans capital confirmé reste affichée
        "capital_non_confirme": {k: e.unconfirmed_equity.get(k)
                                 for k in e.brokers if k not in e.equity},
        # 30 nov. : point de départ de chaque plateforme (écart lisible d'un coup d'œil)
        "capital_depart": {k: journal.first_equity(k) for k in e.equity} if journal else {},
        "courbe": _live_curve(_curve(journal, now), e.equity, now),
        "positions": [{k: r.get(k) for k in ("market", "side", "qty", "entry", "stop", "target",
                                              "platform")} for r in e.open_positions()],
        "trades": journal.recent_trades(50) if journal else [],
        "pnl": pnl_summary(journal, now),
        "evenements": journal.events(50) if journal else [],
        "marches_en_pause": e.paused_markets(),   # A4 : copie sous verrou
        # D2 : causes de pause avec origine, suggestions à valider, analyses, marchés ouvrables
        "causes": e.pause_causes(),
        "verrous": e.verrous(),      # 22 déc. : verrous du réel (socle, limite de perte, admissibilité)
        "pourquoi": e.pourquoi(),    # 26 déc. : pourquoi le robot ne trade pas
        "bilan_regles": BILAN_REGLES,
        "suggestions": e.suggestions(),
        "propositions": e.proposals(),
        "autonome": e.autonomous(),
        "analyses": e.analyses()[:20],
        "marches": [{"symbole": m.symbol, "sens": list(m.sides)}
                    for m in e.settings.markets if m.enabled],
        "rafraichissement_s": e.settings.dashboard.refresh_seconds,   # K6 : config.yaml
    }


@app.post("/api/pause")
def pause(_user: str = Depends(require_auth)) -> dict:
    _engine().pause_entries("tableau de bord")
    return {"statut": _engine().status()}


@app.post("/api/reprendre")
def resume(_user: str = Depends(require_auth)) -> dict:
    _engine().resume_entries()
    return {"statut": _engine().status()}


async def _confirmed_body(request: Request) -> dict:
    """Corps JSON d'une commande sensible : confirmation explicite obligatoire."""
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict) or body.get("confirmer") is not True:
        raise HTTPException(400, "confirmation requise : {\"confirmer\": true}")
    return body


@app.post("/api/ouvrir")
async def forced_open(request: Request, _user: str = Depends(require_auth)) -> dict:
    """D2 : ouverture forcée pendant une pause (exécutée par le moteur au cycle suivant)."""
    body = await _confirmed_body(request)
    return {"message": _engine().request_forced_open(str(body.get("marche", "")),
                                                     str(body.get("sens", "")))}


_short_cache: dict[str, tuple[float, list]] = {}


def second_candles(rows: list) -> list:
    """Bougies Binance de 1 s : [fin, ouv, haut, bas, clôture]."""
    return [[int(r[0]) // 1000 + 1, *(float(v) for v in r[1:5])] for r in rows]


@app.get("/api/bougies")
def short_candles(marche: str, _user: str = Depends(require_auth)) -> dict:
    """14 déc. (propriétaire) : graphique en 1 s, AFFICHAGE SEUL (les décisions restent en 1 h).
    Cryptos seulement : Capital.com ne fournit rien sous la minute."""
    e = _engine()
    market = next((m for m in e.settings.markets
                   if m.symbol == marche and m.platform == "binance" and m.enabled), None)
    if market is None:
        raise HTTPException(status_code=404, detail="pas de bougies 1 s pour ce marché")
    cached = _short_cache.get(market.symbol)
    if cached is None or time.monotonic() - cached[0] >= 0.9:
        try:
            r = httpx.get(f"{e.settings.platforms.binance.market_data_url.rstrip('/')}"
                          "/api/v3/klines", timeout=8,
                          params={"symbol": market.symbol, "interval": "1s", "limit": 72})
            r.raise_for_status()
            cached = (time.monotonic(), second_candles(r.json())[-72:])
        except (httpx.HTTPError, ValueError, TypeError, IndexError):
            raise HTTPException(status_code=502, detail="Binance injoignable") from None
        _short_cache[market.symbol] = cached
    return {"bougies": cached[1]}


@app.post("/api/autonome")
async def autonomy(request: Request, _user: str = Depends(require_auth)) -> dict:
    """14 déc. : le propriétaire confie ou reprend la main."""
    body = await _confirmed_body(request)
    return {"message": _engine().set_autonomous(body.get("actif") is True)}


@app.post("/api/proposition")
async def proposal(request: Request, _user: str = Depends(require_auth)) -> dict:
    """14 déc. : le propriétaire ouvre ou ignore une position proposée par le robot."""
    body = await _confirmed_body(request)
    pid = str(body.get("id", ""))
    if body.get("choix") == "ignorer":
        return {"message": _engine().reject_proposal(pid)}
    return {"message": _engine().validate_proposal(pid)}


@app.post("/api/suggestion")
async def suggestion(request: Request, _user: str = Depends(require_auth)) -> dict:
    """D2 : suggestion de la règle 3 validée par le propriétaire."""
    body = await _confirmed_body(request)
    return {"message": _engine().validate_suggestion(str(body.get("id", "")))}


@app.post("/api/urgence")
async def emergency(request: Request, _user: str = Depends(require_auth)) -> dict:
    """ARRÊT D'URGENCE : fermer toutes les positions. Confirmation explicite obligatoire."""
    await _confirmed_body(request)
    _engine().request_emergency_stop("tableau de bord")
    return {"statut": _engine().status()}
