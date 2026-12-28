"""Telegram (CDC §7, §8) — commandes acceptées UNIQUEMENT depuis TELEGRAM_OWNER_CHAT_ID :
/statut /positions /trades /pnl /vie /pourquoi /rapport /news /agenda /audit /pret /pause /reprendre
/tout_arreter (plus aucune entrée, rien n'est fermé) ; /urgence puis taper ARRÊT (60 s, même confirmation que le tableau de bord) ;
/ouvrir <actif> [achat|vente] et /valider <suggestion>, puis /confirmer (60 s) ; /aide.

Notifications automatiques (via `Notifier.send`) : ouvertures et fermetures, blocages par un
analyste, annonces majeures 1 h avant, disjoncteurs, erreurs, robot muet depuis 5 min.
Messages trop longs découpés (limite Telegram 4096 caractères). Jamais de secret envoyé.

La logique des commandes (`Commands`) est pure et testable ; `TelegramService` n'est que le
transport (python-telegram-bot v21, dans un fil dédié avec sa propre boucle asyncio).
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Any

from telegram import LinkPreviewOptions
from telegram.error import Conflict

from tradebot.interfaces import reports
from tradebot.logs import log

TELEGRAM_LIMIT = 4096
CONFIRM_WINDOW_S = 60
# audit du 18 nov. : aucun aperçu de lien (un titre externe piégé ne s'affiche jamais en carte)
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

HELP = ("/statut /positions /trades /pnl /vie /pourquoi /rapport /news /agenda /audit /pret "
        "/pause /reprendre /tout_arreter (plus aucune entrée, rien n'est fermé) "
        "/urgence (puis taper ARRÊT sous 60 s) "
        "/ouvrir <actif> [achat|vente] /valider <S…> (puis /confirmer sous 60 s) "
        "/strategies /risque /conseillers /suspendre <stratégie> /reactiver <stratégie> <note>")
SIDES = {"achat": "buy", "buy": "buy", "vente": "sell", "sell": "sell"}
URGENCE_WORDS = {"arrêt", "arret"}       # même confirmation que le tableau de bord (D2)


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Découpe aux fins de ligne si possible ; jamais de morceau vide ni trop long."""
    text = text or "(vide)"
    parts: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > 0 else limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return [p for p in parts if p]


class Commands:
    def __init__(self, engine, owner_chat_id: str | int, news=None, ai=None,
                 audits_dir: str = "data/audits", validation_path: str = "data/validation.json",
                 clock: Callable[[], float] = time.time, pin: str = ""):
        self.pin = pin.strip()           # code exigé par /urgence (vide = non exigé)
        self.engine = engine
        self.owner = str(owner_chat_id)
        self.news, self.ai = news, ai
        self.audits_dir, self.validation_path = audits_dir, validation_path
        self._clock = clock
        self._urgence_requested_at: float | None = None
        self._pending: tuple[float, str, tuple] | None = None   # /ouvrir ou /valider à confirmer

    def handle(self, chat_id: str | int, text: str, user_id: str | int | None = None) -> list[str]:
        """Réponses à envoyer. Toute commande d'un autre chat, ou d'un autre utilisateur
        que le propriétaire (S12 : groupe, transfert), est ignorée (aucune réponse)."""
        if not self.owner or str(chat_id) != self.owner:
            return []
        if user_id is not None and str(user_id) != self.owner:
            return []
        words = (text or "").strip().split()
        cmd = words[0].split("@")[0].lower() if words else ""
        args = words[1:]
        e = self.engine
        now = self._clock()
        if cmd in URGENCE_WORDS:
            asked = self._urgence_requested_at
            self._urgence_requested_at = None
            if asked is None or now - asked > CONFIRM_WINDOW_S:
                reply = "Aucun arrêt d'urgence à confirmer (ou délai de 60 s dépassé)."
            else:
                e.request_emergency_stop("Telegram /urgence + ARRÊT")
                reply = "ARRÊT D'URGENCE lancé : fermeture de toutes les positions."
        elif cmd == "/statut":
            reply = reports.status_message(e)
        elif cmd == "/positions":
            reply = reports.positions_message(e)
        elif cmd == "/trades":
            reply = reports.trades_message(e.journal)
        elif cmd == "/pnl":
            p = reports.pnl_summary(e.journal, now)
            rate = "—" if p["reussite_pct"] is None else f"{p['reussite_pct']} %"
            reply = (f"P&L jour : {p['jour']:+.2f}\nP&L 7 jours : {p['sept_jours']:+.2f} "
                     f"({p['trades_7j']} trades, réussite {rate})")
        elif cmd == "/vie":
            reply = reports.life_message(e)
        elif cmd == "/pourquoi":
            reply = reports.pourquoi_message(e)
        elif cmd == "/rapport":
            reply = reports.morning_report(e, self.news, self.ai)
        elif cmd == "/news":
            reply = reports.news_message(self.news, now, self.ai)
        elif cmd == "/agenda":
            reply = reports.agenda_message(self.news, now, ai=self.ai)
        elif cmd == "/audit":
            reply = reports.last_audit(self.audits_dir)
        elif cmd == "/pret":
            reply = reports.readiness_message(
                reports.readiness(e.journal, e.settings, now, self.validation_path))
        elif cmd == "/pause":
            e.pause_entries("commande /pause")
            reply = "Nouvelles entrées en pause. Les positions ouvertes restent gérées."
        elif cmd == "/reprendre":
            e.resume_entries()
            reply = ("Reprise refusée : arrêt d'urgence en cours." if e.control["emergency"]
                     else "Entrées reprises.")
        elif cmd == "/tout_arreter":
            reply = e.stop_all_entries("commande /tout_arreter")
        elif cmd == "/urgence" and self.pin and args[:1] != [self.pin]:
            reply = "Code requis : /urgence <code>."
        elif cmd == "/urgence":
            self._urgence_requested_at = now
            reply = ("⚠️ ARRÊT D'URGENCE : fermer TOUTES les positions au prix du marché ? "
                     f"Tapez ARRÊT dans les {CONFIRM_WINDOW_S} secondes pour confirmer.")
        elif cmd == "/strategies":
            reply = reports.strategies_message(e)
        elif cmd == "/risque":
            reply = reports.risk_message(e)
        elif cmd == "/conseillers":
            reply = reports.advisors_message(e, now)
        elif cmd == "/suspendre":
            reply = e.suspend_strategy(args[0] if args else "", "demande du propriétaire")
        elif cmd == "/reactiver":
            reply = e.reactivate_strategy(args[0] if args else "", " ".join(args[1:]))
        elif cmd == "/ouvrir":
            if not args:
                reply = "Usage : /ouvrir <actif> [achat|vente] — ex. /ouvrir EURUSD vente"
            else:
                side = SIDES.get(args[1].lower(), "") if len(args) > 1 else "buy"
                if not side:
                    reply = "Sens inconnu : achat ou vente."
                else:
                    self._pending = (now, "ouvrir", (args[0].upper(), side))
                    reply = (f"Ouverture forcée de {args[0].upper()} "
                             f"({'achat' if side == 'buy' else 'vente'}) pendant la pause, dans le "
                             "respect des limites (taille, positions max, mode). La pause reste "
                             f"active pour le reste. Envoyez /confirmer dans les "
                             f"{CONFIRM_WINDOW_S} secondes.")
        elif cmd == "/valider":
            sugg = {s["id"]: s for s in e.suggestions()}
            sid = args[0].upper() if args else ""
            if sid not in sugg:
                reply = ("Suggestion introuvable. En attente : " + (", ".join(
                    f"{k} ({v['market']} : {v['text'][:60]})" for k, v in sugg.items())
                    or "aucune"))
            else:
                self._pending = (now, "valider", (sid,))
                reply = (f"Appliquer {sid} — {sugg[sid]['market']} : {sugg[sid]['text']} ? "
                         f"Envoyez /confirmer dans les {CONFIRM_WINDOW_S} secondes.")
        elif cmd == "/confirmer":
            pending, self._pending = self._pending, None
            if pending is None or now - pending[0] > CONFIRM_WINDOW_S:
                reply = ("Rien à confirmer (ou délai de 60 s dépassé). Pour l'arrêt d'urgence : "
                         "/urgence puis tapez ARRÊT.")
            elif pending[1] == "ouvrir":
                reply = e.request_forced_open(*pending[2])
            else:
                reply = e.validate_suggestion(*pending[2])
        else:
            reply = f"Commandes : {HELP}"
        return split_message(reply)


# Deux programmes qui lisent le même bot : Telegram répond « Conflict ». Une erreur isolée (coupure
# réseau, page getUpdates ouverte une fois) est banale ; des erreurs répétées désignent un second
# programme permanent. On alerte, on ne bloque JAMAIS le robot.
CONFLICT_THRESHOLD = 3             # erreurs…
CONFLICT_WINDOW_S = 300            # … en 5 minutes
CONFLICT_ALERT_EVERY_S = 3600      # une alerte par heure au plus
CONFLICT_MESSAGE = ("Telegram : un autre programme utilise le même bot (même jeton). Vos commandes "
                    "peuvent se perdre ; le robot continue. Arrêtez l'autre programme, ou changez "
                    "le jeton dans BotFather (/revoke) puis dans le .env du serveur.")


class TelegramService:
    """Transport python-telegram-bot v21 : polling dans un fil dédié ; `send` est utilisable
    depuis n'importe quel fil (moteur, tâches planifiées). Sans jeton : désactivé."""

    def __init__(self, token: str, owner_chat_id: str | int, commands: Commands | None = None,
                 bot=None, clock: Callable[[], float] = time.monotonic):
        self.on_alert: Callable[[str, str], None] | None = None   # posé par __main__
        self._clock = clock
        self._conflicts: list[float] = []
        self._conflict_alerted: float | None = None
        self.enabled = bool(token and owner_chat_id)
        self._token = token
        self.owner = str(owner_chat_id)
        self.commands = commands
        self._bot: Any = bot
        self._app: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()

    def __repr__(self) -> str:       # jamais de jeton dans les journaux
        return f"TelegramService(enabled={self.enabled})"

    def start(self) -> None:
        if not self.enabled:
            return
        threading.Thread(target=self._run, name="telegram", daemon=True).start()
        self._ready.wait(timeout=30)

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            if self._bot is None:
                self._loop.run_until_complete(self._start_polling())
        except Exception as exc:  # noqa: BLE001
            log("error", f"Telegram indisponible : {type(exc).__name__}")
        finally:
            self._ready.set()
        self._loop.run_forever()

    async def _start_polling(self) -> None:
        from telegram.ext import Application, MessageHandler, filters

        app = Application.builder().token(self._token).build()
        app.add_handler(MessageHandler(filters.Chat(chat_id=int(self.owner))
                                       & filters.User(user_id=int(self.owner)) & filters.TEXT,
                                       self._on_message))
        await app.initialize()
        await app.start()
        if app.updater is None:
            raise RuntimeError("Telegram : aucun updater pour la réception des commandes")
        await app.updater.start_polling(drop_pending_updates=True,
                                        error_callback=self.polling_error)
        self._app, self._bot = app, app.bot

    def polling_error(self, exc: Exception) -> None:
        """Erreur pendant la lecture des messages (python-telegram-bot réessaie seul).
        Ne lève jamais."""
        try:
            if not isinstance(exc, Conflict):
                log("warning", f"Telegram : lecture interrompue ({type(exc).__name__}), "
                               "nouvel essai")
                return
            now = self._clock()
            self._conflicts = [t for t in self._conflicts if now - t < CONFLICT_WINDOW_S] + [now]
            if len(self._conflicts) < CONFLICT_THRESHOLD:
                log("info", "Telegram : conflit de lecture isolé, nouvel essai")
                return
            if (self._conflict_alerted is not None
                    and now - self._conflict_alerted < CONFLICT_ALERT_EVERY_S):
                return
            self._conflict_alerted = now
            (self.on_alert or log)("error", CONFLICT_MESSAGE)
        except Exception as failure:  # noqa: BLE001 - la réception doit continuer
            log("error", f"alerte Telegram impossible : {type(failure).__name__}")

    async def _on_message(self, update, context) -> None:
        if self.commands is None or update.effective_message is None:
            return
        if update.effective_user is None:          # S12 : auteur inconnu -> ignoré
            return
        replies = await asyncio.to_thread(self.commands.handle, update.effective_chat.id,
                                          update.effective_message.text or "",
                                          update.effective_user.id)
        for reply in replies:
            await context.bot.send_message(chat_id=update.effective_chat.id, text=reply,
                                           link_preview_options=NO_PREVIEW)

    def send(self, text: str) -> None:
        """Notification au propriétaire (découpée si trop longue). Ne lève jamais."""
        if not self.enabled or self._loop is None or self._bot is None:
            return
        for part in split_message(text):
            try:
                asyncio.run_coroutine_threadsafe(
                    self._bot.send_message(chat_id=self.owner, text=part,
                                           link_preview_options=NO_PREVIEW), self._loop)
            except Exception as exc:  # noqa: BLE001
                log("error", f"envoi Telegram impossible : {type(exc).__name__}")


def notification_filter(level: str, message: str) -> bool:
    """Ce qui part sur Telegram (CDC §7) : tout sauf le bruit purement informatif de
    connexion ; ouvertures, fermetures, blocages, disjoncteurs, erreurs passent."""
    return not (level == "info" and "connecté" in message)
