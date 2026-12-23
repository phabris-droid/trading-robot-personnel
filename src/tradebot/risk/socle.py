"""Socle du mode RÉEL (mission « sécurité du réel », 22 décembre 2026).

Le robot LIT ce fichier et ne peut jamais l'écrire : sur le VPS il appartient à root et le dossier
est monté en lecture seule dans le conteneur (docker-compose.prod.yml). Ce module ne contient
AUCUN code d'écriture.

Règle : en réel, aucune nouvelle entrée tant que le socle n'est pas présent, lisible, valide ET
rempli. Fichier absent, illisible, mal formé, valeur manquante, négative ou non finie = refus.
Les positions déjà ouvertes restent gérées (stops, sorties) : ce verrou ne touche qu'aux entrées.

Planchers figés (docs/CRITERES_ESSAI_A_BLANC.md, section 3) : le fichier peut être PLUS strict
que ces valeurs, jamais moins strict. « Rempli » veut dire :
  1. les résultats de l'essai à blanc saisis par le propriétaire respectent TOUS les critères ;
  2. le propriétaire a écrit son autorisation (reel_autorise: true, avec une date).
Le passage en réel n'est donc jamais automatique : même des résultats parfaits ne suffisent pas
sans l'autorisation écrite.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import yaml
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, ValidationError

MAX_FILE_BYTES = 16 * 1024            # un socle fait quelques lignes : au-delà, fichier suspect

# --- planchers figés = critères gelés de l'essai à blanc (section 3) -------------------------
PLANCHER_TRADES_FERMES = 400          # critère : 400 trades fermés
PLANCHER_GAIN_MOYEN_R = 0.05          # critère 1 : au moins +0,05 R par trade (≥)
PLANCHER_T = 2.0                      # critère 2 : t d'au moins 2 (≥)
PLAFOND_HASARD = 0.10                 # critère 2 : probabilité de hasard < 0,10 (strict)
PLAFOND_BAISSE_MAX_USD = 10.0         # critère 4 : baisse maximale de 10 $ au plus (≤)
PLANCHER_GAIN_ANNUEL_USD = 5.0        # critère 5 : gain supérieur à 5 $ par an (strict)


def _nombre(valeur):
    """Un nombre YAML (entier ou décimal), jamais un texte ni un booléen."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        raise ValueError("un nombre est attendu")
    return valeur


Nombre = Annotated[float, BeforeValidator(_nombre), Field(allow_inf_nan=False)]
Entier = Annotated[int, BeforeValidator(_nombre)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")      # clé inconnue = socle invalide


class Criteres(_Strict):
    """Seuils du fichier : appliqués seulement s'ils sont PLUS stricts que les planchers."""
    trades_fermes_minimum: Entier = PLANCHER_TRADES_FERMES
    gain_moyen_minimum_r: Nombre = PLANCHER_GAIN_MOYEN_R
    t_minimum: Nombre = PLANCHER_T
    hasard_maximum: Nombre = Field(default=PLAFOND_HASARD, gt=0, le=1)
    baisse_maximale_usd_maximum: Nombre = Field(default=PLAFOND_BAISSE_MAX_USD, gt=0)
    gain_annuel_minimum_usd: Nombre = PLANCHER_GAIN_ANNUEL_USD


class ResultatsEssai(_Strict):
    """Résultats de l'essai à blanc, saisis par le propriétaire (jamais par le robot)."""
    trades_fermes: Entier = Field(ge=0)
    gain_moyen_r: Nombre
    t: Nombre
    hasard: Nombre = Field(ge=0, le=1)
    baisse_maximale_usd: Nombre = Field(ge=0)
    gain_annuel_usd: Nombre
    gain_positif_avec_frais_doubles: StrictBool
    meilleur_que_acheter_garder_btc: StrictBool


class Autorisation(_Strict):
    reel_autorise: StrictBool
    autorise_le: str = ""                          # AAAA-MM-JJ, obligatoire si autorisé


class LimitePerte(_Strict):
    """Arrêt du réel : perte cumulée des trades fermés depuis `reel_depuis` (UTC)."""
    perte_totale_max_usd: Nombre = Field(default=10.0, gt=0, le=100)
    reel_depuis: str                               # AAAA-MM-JJ : activation du réel


class Socle(_Strict):
    version: Entier = Field(ge=1, le=1)
    criteres: Criteres = Field(default_factory=Criteres)
    resultats_essai: ResultatsEssai
    autorisation: Autorisation
    limite_perte: LimitePerte


@dataclass(frozen=True)
class Verdict:
    """Résultat de la lecture : `raison` vide = socle rempli, entrées permises par ce verrou."""
    raison: str
    socle: Socle | None = None

    @property
    def rempli(self) -> bool:
        return not self.raison


def _date(texte: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(texte)
    except (TypeError, ValueError):
        return None


def debut_du_reel_ts(socle: Socle) -> float | None:
    """Minuit UTC de `reel_depuis` ; None si la date est illisible (l'appelant doit alors BLOQUER)."""
    return debut_du_reel_ts_texte(socle.limite_perte.reel_depuis)


def debut_du_reel_ts_texte(texte: str) -> float | None:
    """Même calcul à partir d'une date AAAA-MM-JJ (limite de perte lue dans config.yaml)."""
    jour = _date(texte)
    if jour is None:
        return None
    return dt.datetime(jour.year, jour.month, jour.day, tzinfo=dt.UTC).timestamp()


def lire(chemin: str | Path) -> Verdict:
    """Lit et valide le fichier. Toute anomalie donne un refus clair, jamais une exception."""
    path = Path(chemin)
    try:
        if not path.is_file():
            return Verdict(f"socle absent ({path}) : aucune entrée réelle")
        if path.stat().st_size > MAX_FILE_BYTES:
            return Verdict("socle illisible (fichier trop gros) : aucune entrée réelle")
        brut = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return Verdict("socle illisible : aucune entrée réelle")
    if not isinstance(brut, dict):
        return Verdict("socle invalide (le fichier doit être un dictionnaire) : aucune entrée réelle")
    try:
        socle = Socle.model_validate(brut)
    except ValidationError as exc:
        premiere = exc.errors()[0]
        champ = ".".join(str(p) for p in premiere["loc"]) or "?"
        return Verdict(f"socle invalide ({champ}) : aucune entrée réelle")
    if _date(socle.limite_perte.reel_depuis) is None:
        return Verdict("socle invalide (limite_perte.reel_depuis : date AAAA-MM-JJ attendue) : "
                       "aucune entrée réelle")
    return Verdict("", socle)


def criteres_manquants(socle: Socle) -> list[str]:
    """Critères de l'essai non respectés (seuil effectif = le plus strict du plancher et du fichier)."""
    c, r = socle.criteres, socle.resultats_essai
    trades = max(c.trades_fermes_minimum, PLANCHER_TRADES_FERMES)
    gain = max(c.gain_moyen_minimum_r, PLANCHER_GAIN_MOYEN_R)
    t_min = max(c.t_minimum, PLANCHER_T)
    hasard = min(c.hasard_maximum, PLAFOND_HASARD)
    baisse = min(c.baisse_maximale_usd_maximum, PLAFOND_BAISSE_MAX_USD)
    annuel = max(c.gain_annuel_minimum_usd, PLANCHER_GAIN_ANNUEL_USD)
    manque: list[str] = []
    if r.trades_fermes < trades:
        manque.append(f"trades fermés {r.trades_fermes} sur {trades} requis")
    if r.gain_moyen_r < gain:
        manque.append(f"gain moyen {r.gain_moyen_r:+.2f} R sur {gain:+.2f} R requis")
    if r.t < t_min:
        manque.append(f"t {r.t:.2f} sur {t_min:g} requis")
    if not r.hasard < hasard:
        manque.append(f"probabilité de hasard {r.hasard:.2f} (moins de {hasard:g} requis)")
    if r.baisse_maximale_usd > baisse:
        manque.append(f"baisse maximale {r.baisse_maximale_usd:g} $ (au plus {baisse:g} $)")
    if not r.gain_annuel_usd > annuel:
        manque.append(f"gain annuel {r.gain_annuel_usd:g} $ (plus de {annuel:g} $ requis)")
    if not r.gain_positif_avec_frais_doubles:
        manque.append("gain non positif avec les frais doublés")
    if not r.meilleur_que_acheter_garder_btc:
        manque.append("pas meilleur que acheter-et-garder BTC")
    return manque


def verifier(chemin: str | Path) -> Verdict:
    """Verdict complet : fichier valide, critères de l'essai respectés, autorisation écrite."""
    lu = lire(chemin)
    if not lu.rempli or lu.socle is None:
        return lu
    socle = lu.socle
    manque = criteres_manquants(socle)
    if manque:
        return Verdict("socle non rempli : " + " ; ".join(manque[:4])
                       + (f" (+{len(manque) - 4} autres)" if len(manque) > 4 else ""), socle)
    aut = socle.autorisation
    if not aut.reel_autorise or _date(aut.autorise_le) is None:
        return Verdict("socle non rempli : autorisation écrite du propriétaire absente "
                       "(autorisation.reel_autorise et autorise_le)", socle)
    if not math.isfinite(socle.limite_perte.perte_totale_max_usd):
        return Verdict("socle invalide (limite_perte) : aucune entrée réelle", socle)
    return Verdict("", socle)
