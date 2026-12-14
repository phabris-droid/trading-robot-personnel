"""Mot de passe du tableau de bord choisi par le propriétaire (14 déc.) et sessions.

Le mot de passe n'est jamais enregistré en clair : seule son empreinte scrypt (avec sel) est
écrite dans data/. Fichier supprimé = retour au DASHBOARD_PASSWORD du .env (oubli)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
from collections.abc import Callable
from pathlib import Path

SESSION_S = 12 * 3600
MAX_SESSIONS = 50
MAX_PASSWORD_LEN = 128
_N, _R, _P = 2 ** 14, 8, 1


def _digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)


def save_password(path: Path, password: str) -> None:
    salt = secrets.token_bytes(16)
    record = {"sel": salt.hex(), "empreinte": _digest(password, salt).hex()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)          # jamais de fichier à moitié écrit


def matches_saved(path: Path, password: str) -> bool:
    """Fichier illisible ou abîmé : refus (jamais de retour silencieux à l'ancien mot de passe)."""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        salt, expected = bytes.fromhex(record["sel"]), bytes.fromhex(record["empreinte"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return hmac.compare_digest(_digest(password, salt), expected)


class Sessions:
    """Sessions en mémoire : un redémarrage du robot redemande le mot de passe."""

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._until: dict[str, float] = {}      # empreinte du jeton -> fin de validité
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def open(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._until = {k: v for k, v in self._until.items() if v > now}
            while len(self._until) >= MAX_SESSIONS:
                self._until.pop(next(iter(self._until)))
            self._until[self._key(token)] = now + SESSION_S
        return token

    def valid(self, token: str) -> bool:
        with self._lock:
            return bool(token) and self._until.get(self._key(token), 0.0) > self._clock()

    def close(self, token: str) -> None:
        with self._lock:
            self._until.pop(self._key(token), None)

    def close_all(self) -> None:
        with self._lock:
            self._until.clear()
