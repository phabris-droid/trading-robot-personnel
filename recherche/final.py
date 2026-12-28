"""Test sur les données mises de côté. UNE SEULE FOIS : le résultat est écrit dans
recherche/FINAL_UTILISE.txt et le programme refuse ensuite de se relancer.

    python -m recherche.final
"""
from __future__ import annotations

from pathlib import Path

from recherche import donnees, tendance as t

TEMOIN = Path(__file__).with_name("FINAL_UTILISE.txt")
DEPUIS = "2024-12-22"


def verdict(candidate: dict, panier: dict, btc: dict) -> list[tuple[str, bool]]:
    return [("plus de 4 % par an", candidate["an"] > t.EARN),
            ("Sharpe supérieur au panier", candidate["sharpe"] > panier["sharpe"]),
            ("Sharpe supérieur au BTC", candidate["sharpe"] > btc["sharpe"])]


def main():
    if TEMOIN.exists():
        raise SystemExit(f"Les données mises de côté ont déjà été utilisées : voir {TEMOIN}")
    avant, app_a, cr_a = donnees.charger()
    nets = {v: t.rendements(avant, t.poids(avant, app_a, cr_a, v), cr_a)[0].loc["2008-01-01":]
            for v in t.VARIANTES}
    candidate = t.choisir(nets, donnees.FIN_CONSTRUCTION)

    prix, app, cryptos = donnees.charger(final=True)
    r = t.rendements(prix, t.poids(prix, app, cryptos, candidate), cryptos)[0].loc[DEPUIS:]
    base = t.panier(prix, app, cryptos).loc[DEPUIS:]
    btc = prix["BTCUSDT"].pct_change(fill_method=None).loc[DEPUIS:]
    lignes = [f"période : {r.index[0].date()} -> {r.index[-1].date()} ; candidate : {candidate}",
              t.ligne(f"candidate {candidate}", r), t.ligne("panier à parts égales", base),
              t.ligne("acheter et garder BTC", btc), "Earn : +4,0 % par an (fixé d'avance)"]
    conditions = verdict(t.mesures(r), t.mesures(base), t.mesures(btc))
    lignes += [f"- {nom} : {'oui' if ok else 'NON'}" for nom, ok in conditions]
    lignes.append("HYPOTHÈSE " + ("non rejetée" if all(ok for _, ok in conditions) else "REJETÉE"))
    texte = "\n".join(lignes) + "\n"
    TEMOIN.write_text(texte, encoding="utf-8")
    print(texte)


if __name__ == "__main__":
    main()
