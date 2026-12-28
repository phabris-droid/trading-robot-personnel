"""python -m research.essai : essai à blanc fidèle, une vérification par minute.

Prix publics Binance seulement : aucune clé, aucun .env, aucun ordre. Variables facultatives :
ESSAI_ETAT (dossier), ESSAI_ECOUTE, ESSAI_PORT. Les erreurs vont dans essai.log du dossier d'état.
"""
from __future__ import annotations

import html
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx
import pandas as pd
from tradebot.settings import load_settings

from research.essai import ecarts, moteur

RACINE = Path(__file__).resolve().parents[2]
DOSSIER = Path(os.environ.get("ESSAI_ETAT") or RACINE.parent / "essai_a_blanc" / "fidele")
PORT = int(os.environ.get("ESSAI_PORT", "8769"))
COLONNES = ["ts", "close_ts", "open", "high", "low", "close", "volume"]
log = logging.getLogger("essai")


def bougies(http, url: str, marche: str, intervalle: str, depuis: int | None = None) -> pd.DataFrame:
    """Bougies publiques, la dernière étant en cours. `depuis` : toutes depuis cet instant."""
    lignes, debut = [], depuis
    while True:
        params = {"symbol": marche, "interval": intervalle, "limit": 1000}
        if debut is not None:
            params["startTime"] = debut * 1000
        r = http.get(f"{url.rstrip('/')}/api/v3/klines", params=params, timeout=20)
        r.raise_for_status()
        lot = r.json()
        lignes += [[int(k[0]) // 1000, (int(k[6]) + 1) // 1000, *(float(x) for x in k[1:6])]
                   for k in lot]
        if depuis is None or len(lot) < 1000:
            return pd.DataFrame(lignes, columns=COLONNES)
        debut = lignes[-1][1]


def sauver(etat: dict, chemin: Path) -> None:
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(etat), encoding="utf-8")
    tmp.replace(chemin)                                   # jamais de fichier à moitié écrit


def tour(etat: dict, s, http, jours: dict, maintenant: float) -> list[str]:
    """Un passage sur tous les marchés ; renvoie les marchés en erreur (les autres continuent)."""
    url, erreurs = s.platforms.binance.market_data_url, []
    for marche in moteur.MARCHES:
        try:
            df = jours.get(marche)
            if df is None or maintenant >= df["close_ts"].iloc[-1]:
                df = jours[marche] = bougies(http, url, marche, "1d")
            depuis = etat["verifie"].get(marche, int(maintenant) - 60)
            minutes = (bougies(http, url, marche, "1m", depuis - depuis % 60)
                       if marche in etat["positions"] else pd.DataFrame(columns=COLONNES))
            avait = marche in etat["positions"]
            moteur.pas(etat, s, marche, df, minutes, maintenant)
            pos = etat["positions"].get(marche)
            # achat de ce passage : le stop se vérifie depuis l'entrée, pas depuis la détection
            etat["verifie"][marche] = int(pos["entree_ts"] if pos and not avait else maintenant)
        except Exception:
            log.exception("%s : passage impossible", marche)
            erreurs.append(marche)
    return erreurs


def rapport_ecarts(etat: dict, s, jours: dict) -> None:
    lignes = []
    for marche, df in jours.items():
        lignes += ecarts.comparer(etat, marche,
                                  ecarts.backtest(s, marche, df, etat["debut"]))
    ecarts.ecrire(lignes, DOSSIER / "ecarts.csv")


def page(etat: dict, vue: dict) -> str:
    lignes = "".join(
        f"<tr><td>{m}</td><td>{html.escape(json.dumps(etat['positions'].get(m) or 'attend'))}</td></tr>"
        for m in moteur.MARCHES)
    ventes = "".join(f"<tr><td>{t['marche']}</td><td>{t['r']:+.2f} R</td><td>{t['motif']}</td></tr>"
                     for t in etat["fermees"][::-1][:20])
    return (f"<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=60>"
            f"<title>Essai à blanc fidèle</title><h2>Cassure 1 jour, argent fictif</h2>"
            f"<p>Solde {etat['solde']:.2f} $ — {len(etat['fermees'])} trades fermés — vu à "
            f"{vue.get('heure', '…')} {html.escape(vue.get('erreur', ''))}</p>"
            f"<table>{lignes}</table><h3>Dernières ventes</h3><table>{ventes}</table>")


def main() -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[RotatingFileHandler(DOSSIER / "essai.log", maxBytes=1_000_000,
                                                      backupCount=3, encoding="utf-8"),
                                  logging.StreamHandler()])
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = load_settings(RACINE / "config" / "config.yaml", env={})
    chemin = DOSSIER / "etat.json"
    etat = (json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists()
            else moteur.etat_initial(time.time()))
    vue: dict = {}

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            corps = page(etat, vue).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

        def log_message(self, *a):
            pass

    serveur = ThreadingHTTPServer((os.environ.get("ESSAI_ECOUTE", "127.0.0.1"), PORT), Page)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    log.info("essai démarré, page sur le port %s, état dans %s", PORT, DOSSIER)
    http, jours, rapport = httpx.Client(), {}, None
    try:
        while True:
            depart = time.time()
            erreurs = tour(etat, s, http, jours, depart)
            vue.update(heure=time.strftime("%H:%M:%S"),
                       erreur=f"erreur : {', '.join(erreurs)}" if erreurs else "")
            try:
                sauver(etat, chemin)
                if rapport != int(depart // 3600) and jours:     # backtest comparé chaque heure
                    rapport_ecarts(etat, s, jours)
                    rapport = int(depart // 3600)
            except Exception:
                log.exception("écriture de l'état ou des écarts impossible")
            time.sleep(max(0.0, 60 - (time.time() - depart)))
    except BaseException:
        log.exception("essai arrêté")
        raise


if __name__ == "__main__":
    main()
