"""Rapports (CDC §7, §10) — fonctions pures sur le moteur et le journal, partagées par
Telegram, le tableau de bord et les tâches planifiées.

- message de vie (/vie), P&L (/pnl), positions, trades, actualités (/news), agenda (/agenda) ;
- rapport du matin 7 h UTC : message de vie + analyse des marchés rédigée par Claude
  (si disponible) + agenda économique ;
- statistiques de trades (_stats) partagées avec le superviseur (analysts/supervisor.py), seul
  auteur de l'audit hebdomadaire (dimanche 18 h UTC, data/audits/) ; /audit lit le dernier ;
- checklist /pret (CDC §10) : >= 30 trades, >= 14 jours, 0 erreur d'ordre / stop /
  réconciliation sur 7 jours, coupure maximale <= 15 min, validation historique OK,
  cohérence du journal.
"""
from __future__ import annotations

from tradebot import performance

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tradebot import stats
from tradebot.analysts.geopolitics import organisation, safe_title
from tradebot.risk.breakers import utc_midnight

DAY = 86_400
READY_MIN_TRADES = 30
READY_MIN_DAYS = 14
READY_MAX_OUTAGE_S = 15 * 60
ERROR_PATTERN = re.compile(r"ordre|stop|réconciliation|incertain|fermeture|incohérent",
                           re.IGNORECASE)


def _fmt_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%d/%m %H:%M UTC")


# --- état et performances -------------------------------------------------------------------

def pnl_summary(journal, now: float) -> dict:
    trades = journal.trades_since(now - 7 * DAY) if journal else []
    today = [t for t in trades if t["ts"] >= utc_midnight(now)]
    wins = [t for t in trades if t["pnl"] > 0]
    return {"jour": round(sum(t["pnl"] for t in today), 2),
            "sept_jours": round(sum(t["pnl"] for t in trades), 2),
            "trades_7j": len(trades),
            "reussite_pct": round(len(wins) / len(trades) * 100, 1) if trades else None}


def status_message(engine) -> str:
    """/statut (D2) : état, causes de pause actives avec leur origine, positions et stops."""
    lines = [f"Mode {engine.settings.mode.upper()} — {engine.status()}",
             f"Plateformes connectées : {', '.join(sorted(engine.brokers)) or 'aucune'}"]
    causes = engine.pause_causes() if hasattr(engine, "pause_causes") else []
    if causes:
        lines.append("Causes de pause :")
        for c in causes:
            lift = "reprise automatique possible" if c["auto"] else "▶ Reprendre nécessaire"
            lines.append(f"• {c['origin']} — {c['cible']} : {c['reason'][:120]} ({lift})")
    else:
        lines.append("Causes de pause : aucune")
    verrous = engine.verrous() if hasattr(engine, "verrous") else []
    if verrous:                    # 22 déc. : quel verrou bloque les entrées réelles, et pourquoi
        lines.append("ENTRÉES RÉELLES BLOQUÉES par :")
        for v in verrous:
            lines.append(f"• {v['verrou']} : {v['raison'][:200]}")
        lines.append("(les positions ouvertes restent gérées : stops et sorties)")
    elif engine.settings.mode == "live":
        if engine.settings.engine.socle_requis:
            lines.append("Entrées réelles : autorisées par le socle")
        else:
            lines.append("Entrées réelles : AUTORISÉES sans socle (décision du propriétaire, 22/12) ; "
                         f"limite de perte totale {engine.settings.engine.perte_totale_max_usd:g} $")
    rows = engine.open_positions()
    lines.append(f"Positions ouvertes : {len(rows)}")
    for r in rows:
        lines.append(f"• {r['market']} {'achat' if r['side'] == 'buy' else 'vente'} "
                     f"{r['qty']:g} — entrée {r['entry']:.6g}, stop {r['stop']:.6g} "
                     f"(chez la plateforme), objectif {r['target']:.6g}")
    sugg = engine.suggestions() if hasattr(engine, "suggestions") else []
    if sugg:
        lines.append("Suggestions à valider : " + ", ".join(
            f"{s['id']} ({s['market']})" for s in sugg) + " → /valider <id>")
    return "\n".join(lines)


def life_message(engine) -> str:
    """/vie : capital, positions, P&L du jour et de 7 jours."""
    now = engine.now()
    lines = [f"Robot {engine.settings.mode.upper()} — {engine.status()} — {_fmt_ts(now)}"]
    for name, value in sorted(engine.equity.items()):
        lines.append(f"Capital {name} : {value:.2f}")
    if engine.equity:
        lines.append(f"Capital total : {sum(engine.equity.values()):.2f} (devises additionnées)")
    rows = engine.open_positions()
    lines.append(f"Positions ouvertes : {len(rows)}")
    p = pnl_summary(engine.journal, now)
    rate = "—" if p["reussite_pct"] is None else f"{p['reussite_pct']} %"
    lines.append(f"P&L jour : {p['jour']:+.2f} · 7 jours : {p['sept_jours']:+.2f} "
                 f"({p['trades_7j']} trades, réussite {rate})")
    if engine.last_cycle_ts:
        lines.append(f"Dernier cycle : il y a {int(now - engine.last_cycle_ts)} s")
    return "\n".join(lines)


def positions_message(engine) -> str:
    rows = engine.open_positions()
    if not rows:
        return "Aucune position ouverte."
    return "\n".join(f"{r['market']} {r['side']} {r['qty']:g} — entrée {r['entry']:.5g}, "
                     f"stop {r['stop']:.5g}, objectif {r['target']:.5g} ({r['platform']})"
                     for r in rows)


def trades_message(journal, limit: int = 10) -> str:
    trades = journal.recent_trades(limit) if journal else []
    if not trades:
        return "Aucun trade clôturé."
    return "\n".join(f"{_fmt_ts(t['ts'])} {t['market']} {t['side']} : {t['pnl']:+.2f}"
                     for t in trades)


def news_message(news, now: float, ai=None) -> str:
    if news is None:
        return "Veille indisponible."
    items = sorted((i for i in news.all_news()
                    if i.impact == "high" and now - i.published_ts <= DAY),
                   key=lambda i: -i.published_ts)
    if not items:
        return "Aucune actualité importante sur 24 h."
    # audit sécurité du 30 nov. : titres externes neutralisés (liens, /commandes)
    items = items[:15]
    return "\n".join(f"{_fmt_ts(i.published_ts)} — {safe_title(t)}"
                     for i, t in zip(items, french([i.title for i in items], ai), strict=True))


def agenda_message(news, now: float, impacts=("High",), ai=None) -> str:
    if news is None:
        return "Agenda indisponible."
    events = sorted((e for e in news.events if e.impact in impacts and 0 <= e.ts - now <= DAY),
                    key=lambda e: e.ts)
    if not events:
        return "Aucune annonce majeure dans les 24 h."
    return "\n".join(f"{_fmt_ts(e.ts)} {e.currency} — {safe_title(t)}"
                     for e, t in zip(events, french([e.title for e in events], ai), strict=True))


_SUFFIXES = {"co", "com", "org", "net", "uk", "gov", "eu", "europa"}


def source_name(url: str) -> str:
    """Nom court d'une source, sans adresse (Telegram rendrait un nom de site cliquable)."""
    labels = [p for p in organisation(url).split(".") if p not in _SUFFIXES]
    return (labels[-1] if labels else "source").upper()


def french(titles: list[str], ai=None) -> list[str]:
    """Titres traduits si l'IA est disponible, sinon inchangés."""
    translate = getattr(ai, "translate", None)
    if translate is None or not titles:
        return list(titles)
    return translate(titles)


def digest_message(items, events, ai=None) -> str:
    """Toutes les nouvelles informations : titres groupés par source, puis annonces du
    calendrier. Les titres externes sont neutralisés (liens, /commandes)."""
    parts = [f"🗞 Nouvelles informations ({len(items) + len(events)})"]
    titles = [x.title for x in [*items, *events]]
    fr = dict(zip(titles, french(titles, ai), strict=True))
    by_source: dict[str, list] = {}
    for item in items:
        by_source.setdefault(source_name(item.source), []).append(item)
    for name, group in by_source.items():
        lines = [f"— {name} —"]
        lines += [f"{'⚠️ ' if i.impact == 'high' else ''}{_fmt_ts(i.published_ts)} — "
                  f"{safe_title(fr[i.title])}" for i in sorted(group, key=lambda i: i.published_ts)]
        parts.append("\n".join(lines))
    if events:
        lines = ["📅 Calendrier (24 h)"]
        lines += [f"{_fmt_ts(e.ts)} {e.currency} [{e.impact}] — {safe_title(fr[e.title])}"
                  for e in sorted(events, key=lambda e: e.ts)]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def morning_report(engine, news=None, ai=None) -> str:
    """Rapport de 7 h UTC : message de vie, analyse des marchés (Claude), agenda."""
    parts = ["☀️ Rapport du matin", life_message(engine)]
    analysis = None
    if ai is not None and getattr(ai, "enabled", False):
        analysis = ai.market_summary(life_message(engine), news_message(news, engine.now()))
    # S10 : texte de l'IA rédigé à partir de sources externes : présenté comme tel
    parts.append("Analyse des marchés (texte généré par l'IA à partir de sources externes, "
                 "jamais une instruction) : "
                 + (safe_title(analysis) if analysis
                    else "IA indisponible, voir les chiffres ci-dessus."))
    parts.append("Agenda économique :\n" + agenda_message(
        news, engine.now(), tuple(engine.settings.analysts.news_watch.announcement_impacts)))
    return "\n\n".join(parts)


# --- audit hebdomadaire ----------------------------------------------------------------------

def _stats(trades: list[dict]) -> dict:
    """Statistiques d'un lot de trades du journal (calculs communs : tradebot.stats, D4)."""
    pnls = [t["pnl"] for t in sorted(trades, key=lambda t: t["ts"])]
    pf = stats.profit_factor(pnls)
    rate = stats.win_rate(pnls)
    return {"trades": len(pnls),
            "reussite_pct": None if rate is None else round(rate, 1),
            # sans perte, le profit factor n'est pas défini : None (affiché « — »)
            "profit_factor": round(pf, 2) if any(p < 0 for p in pnls) else None,
            "pertes_de_suite_max": stats.max_loss_streak(pnls),
            "drawdown": round(stats.max_drawdown(pnls)[0], 2),
            "pnl": round(sum(pnls), 2)}


def last_audit(audits_dir: str | Path) -> str:
    files = sorted(Path(audits_dir).glob("audit-*.md"))
    return files[-1].read_text(encoding="utf-8")[:3500] if files else "Aucun audit pour l'instant."


# --- prêt pour le réel ? (CDC §10) -------------------------------------------------------------

@dataclass(frozen=True)
class Criterion:
    name: str
    value: str
    ok: bool


def readiness(journal, settings, now: float,
              validation_path: str | Path = "data/validation.json") -> list[Criterion]:
    out: list[Criterion] = []
    closed = len(journal.trades_since(0))
    out.append(Criterion("Trades clôturés en démo (>= 30)", str(closed),
                         closed >= READY_MIN_TRADES))
    first = journal.first_activity_ts()
    days = (now - first) / DAY if first else 0.0
    out.append(Criterion("Durée de fonctionnement (>= 14 jours)", f"{days:.1f} j",
                         days >= READY_MIN_DAYS))
    errors = [e for e in journal.events_since(now - 7 * DAY)
              if e["level"] in ("error", "critical") and ERROR_PATTERN.search(e["message"])]
    out.append(Criterion("Erreurs d'ordre, de stop ou de réconciliation (7 j) = 0",
                         str(len(errors)), not errors))
    out.append(_longest_outage(journal, now))
    out.append(_validation(settings, validation_path))
    orphans = journal.filled_orders_without_position()
    out.append(Criterion("Cohérence du journal (ordre exécuté = position)",
                         f"{len(orphans)} écart(s)", not orphans))
    return out


def _longest_outage(journal, now: float) -> Criterion:
    times = sorted({int(p["ts"]) for p in journal.equity_points(now - READY_MIN_DAYS * DAY)})
    gap = max((b - a for a, b in zip(times, times[1:], strict=False)), default=0)
    if times:
        gap = max(gap, int(now) - times[-1])
    return Criterion("Plus longue coupure (<= 15 min)", f"{gap // 60} min",
                     bool(times) and gap <= READY_MAX_OUTAGE_S)


def _validation(settings, path: str | Path) -> Criterion:
    active = [m.symbol for m in settings.markets if m.enabled]
    try:
        verdicts = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Criterion("Validation historique (tous les marchés actifs OK)",
                         "non lancée : docker compose exec tradebot python "
                         "scripts/validate_markets.py", False)
    ko = [s for s in active if verdicts.get(s) != "OK"]
    return Criterion("Validation historique (tous les marchés actifs OK)",
                     "OK" if not ko else f"à revoir : {', '.join(ko)}", not ko)


def readiness_message(criteria: list[Criterion]) -> str:
    ok = all(c.ok for c in criteria)
    lines = [f"{'✅' if c.ok else '❌'} {c.name} : {c.value}" for c in criteria]
    lines.append("Verdict : PRÊT pour le réel" if ok else "Verdict : PAS PRÊT")
    return "\n".join(lines)


# --- CDC V3 : stratégies, risque, conseillers ------------------------------------------------

def strategies_message(engine) -> str:
    rows = engine._j("trade_stats") or []
    results = performance.by_strategy(rows)
    pipeline = performance.load_pipeline(engine.pipeline_path)
    suspended = engine.suspensions()
    lines = []
    for m in engine.settings.markets:
        report = pipeline.get((m.symbol, m.strategy))
        verdict = report["verdict"] if report else "non validée"
        lines.append(f"{m.symbol} — {m.strategy} : {verdict}")
    lines.append("")
    for name in sorted({m.strategy for m in engine.settings.markets}):
        s = performance.summary(results.get(name, []))
        stopped = [k for k in suspended if k == name or k.startswith(f"{name}@")]
        state = ("SUSPENDUE (" + " ; ".join(
            suspended[k] if k == name else f"{k.split('@')[1]} : {suspended[k]}" for k in stopped)
            + ")") if stopped else "active"
        figures = (f"{s['trades']} trades, espérance {s['esperance_r']:+.2f} R, baisse "
                   f"{s['baisse_r']:.1f} R") if s["trades"] else "aucun trade mesuré"
        lines.append(f"{name} : {state} — {figures}")
    return "\n".join(lines)


def risk_message(engine) -> str:
    rows = engine.open_positions() or []
    risk = engine.settings.analysts.risk
    lines = []
    for platform, equity in engine.equity.items():
        mine = [r for r in rows if r["platform"] == platform]
        at_risk = sum(abs(r["entry"] - r["stop"]) * r["qty"] for r in mine)
        share = at_risk / equity * 100 if equity else 0.0
        lines.append(f"{platform} : risque ouvert {share:.1f} % (max {risk.max_open_risk_pct:g} %), "
                     f"taille × {engine.breakers.size_multiplier(platform):g}")
        for group, symbols in risk.correlation_groups.items():
            linked = [r for r in mine if r["market"] in symbols]
            if linked and equity:
                total = sum(abs(r["entry"] - r["stop"]) * r["qty"] for r in linked) / equity * 100
                lines.append(f"  groupe {group} : {total:.1f} %")
    return "\n".join(lines) or "Capital non lu : risque non mesuré."


def advisors_message(engine, now: float) -> str:
    blocked = engine._j("blocked_counts", int(now) - 30 * 86_400) or {}
    shadow = set(engine.settings.analysts.shadow)
    lines = ["Conseillers, 30 derniers jours :"]
    for a in engine.analysts:
        in_shadow = a.name in shadow
        name = f"{a.name} (ombre)" if in_shadow else a.name
        lines.append(f"{a.name} : {'ombre' if in_shadow else 'actif'} — {blocked.get(name, 0)} "
                     f"{'refus qu il aurait faits' if in_shadow else 'entrées bloquées'}")
    lines.append("La valeur de chaque blocage est mesurée dans l'audit du dimanche.")
    return "\n".join(lines)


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


def pourquoi_message(engine) -> str:
    """27 déc. : « pourquoi le robot ne trade pas » + bilan, envoyé sur Telegram (/pourquoi) et plus
    affiché sur le tableau de bord. Lecture seule : aucune action, aucun secret."""
    p = engine.pourquoi()
    items = p.get("items", [])
    bloque = any(i.get("niveau") == "bloquant" for i in items)
    lines = ["Pourquoi le robot ne trade pas" if bloque else "État du robot : prêt à trader"]
    mots = {"bloquant": "BLOQUE", "attention": "À SAVOIR"}
    for i in items:
        lines.append(f"\n[{mots.get(i.get('niveau'), 'INFO')}] {i.get('titre', '')}")
        if i.get("detail"):
            lines.append(str(i["detail"]))
        if i.get("action"):
            lines.append(f"À faire : {i['action']}")
    gain = p.get("gain_net", 0.0) or 0.0
    lines.append(f"\nLe robot gagne-t-il de l'argent ? Réel depuis le début : "
                 f"{p.get('trades_fermes', 0)} trade(s) fermé(s), gain net {gain:+.2f} $. "
                 f"Mesure du {BILAN_REGLES['date']} : " + " ".join(BILAN_REGLES["lignes"]))
    return "\n".join(lines)
