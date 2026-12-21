"""Validation V3 (CDC V3 §4) des 3 stratégies sur les 6 marchés. Lecture de fichiers seulement :
aucun ordre, aucun réseau.

    python scripts/validation_v3.py DOSSIER_DES_BOUGIES

Fichiers attendus : <plateforme>_<SYMBOLE>.csv (bougies 1 h). Sorties : data/pipeline.json,
data/registre_essais.jsonl (tous les essais, y compris les échecs).
Les données scellées d'un essai déjà fait avec les mêmes paramètres ne sont pas rejouées.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from tradebot import pipeline
from tradebot.backtest import load_csv
from tradebot.settings import load_settings
from tradebot.strategies import REGISTRY

REGISTRE, SORTIE = Path("data/registre_essais.jsonl"), Path("data/pipeline.json")


def one(args):
    folder, market, trials = args
    settings = load_settings(env={})
    df = load_csv(Path(folder) / f"{market.platform}_{market.symbol}.csv")
    limit = settings.risk.max_drawdown_pct / settings.risk.risk_per_trade_pct
    return pipeline.evaluate(df, market, settings, trials, max_drawdown_r=limit)


def main() -> int:
    folder = sys.argv[1]
    settings = load_settings(env={})
    done = {e["cle"]: e for e in pipeline.read_registry(REGISTRE)}
    todo, old = [], []
    for base in settings.markets:
        for name in REGISTRY:
            market = base.model_copy(update={"strategy": name})
            key = pipeline.trial_key(base.symbol, name,
                                     settings.strategies.params(name))
            if key in done:
                old.append(done[key]["rapport"])
            else:
                todo.append((key, market))
    trials = len(done) + len(todo)          # plus on essaie, plus l'exigence monte
    with ProcessPoolExecutor(10) as ex:
        reports = list(ex.map(one, [(folder, m, trials) for _k, m in todo]))
    pipeline.finalize(reports)
    for (key, _m), rep in zip(todo, reports, strict=True):
        pipeline.append_registry(REGISTRE, {"cle": key, "date": time.strftime("%Y-%m-%d"),
                                            "rapport": rep.as_dict()})
    rows = old + [r.as_dict() for r in reports]
    SORTIE.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['marche']:8} {r['strategie']:15} {r['verdict']:13} {r['echec']:55} "
              f"{r['mesures']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
