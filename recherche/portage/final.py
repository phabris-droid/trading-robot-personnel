"""Données mises de côté (2025-01-01 -> 2026-11-30), UNE SEULE FOIS.

    python -m recherche.portage.final
"""
from __future__ import annotations

from pathlib import Path

from recherche.portage import analyse, donnees, strategie as st

TEMOIN = Path(__file__).with_name("FINAL_UTILISE.txt")
DEPUIS, JUSQU = "2025-01-01", "2026-11-30"


def main():
    if TEMOIN.exists():
        raise SystemExit(f"Les données mises de côté ont déjà été utilisées : voir {TEMOIN}")
    spot, perp, haut, taux, tete = analyse.preparer(analyse.FIN)
    nets = {v: st.rendements(st.poids(v, spot, perp, taux, tete), spot, perp, haut, taux)[0]
            .loc[analyse.DEBUT:] for v in st.VARIANTES}
    cand = st.choisir(nets)
    assert st.mesures(nets[cand])["an"] > st.EARN_HAUT, "rejet en construction : ne pas ouvrir"

    donnees.telecharger("2024-12-01", JUSQU)
    spot, perp, haut, taux, tete = analyse.preparer(JUSQU)
    w = st.poids(cand, spot, perp, taux, tete)
    r, liq = st.rendements(w, spot, perp, haut, taux)
    r = r.loc[DEPUIS:]
    double = st.rendements(w, spot, perp, haut, taux, frais_x=2)[0].loc[DEPUIS:]
    refs = {k: v.loc[DEPUIS:] for k, v in analyse.references(spot, tete).items()}
    m = st.mesures(r)
    lignes = [f"période : {r.index[0].date()} -> {r.index[-1].date()} ; candidate : {cand}",
              st.ligne(f"candidate {cand}", r), st.ligne("frais et glissement doublés", double)]
    lignes += [st.ligne(k, v) for k, v in refs.items()]
    lignes.append("Earn : +2 à +5 %/an (2 à 5 $)")
    lignes.append(" ; ".join(f"{an} : {100 * ((1 + r[str(an)]).prod() - 1):+.1f} %" for an in (2025, 2026)))
    btc = spot["BTCUSDT"]
    haussier = (btc > btc.rolling(200).mean()).shift(2).fillna(False).astype(bool).loc[DEPUIS:]
    lignes.append(f"BTC au-dessus de sa moyenne 200 j : {100 * st.mesures(r[haussier])['an']:+.1f} %/an ; "
                  f"en dessous : {100 * st.mesures(r[~haussier])['an']:+.1f} %/an")
    conditions = [("plus de 5 % par an", m["an"] > st.EARN_HAUT),
                  ("pire baisse de 10 % au plus", m["creux"] <= 0.10),
                  ("positif avec frais doublés", st.mesures(double)["an"] > 0)]
    lignes += [f"- {nom} : {'oui' if ok else 'NON'}" for nom, ok in conditions]
    lignes.append("PISTE " + ("non rejetée" if all(ok for _, ok in conditions) else "REJETÉE"))
    texte = "\n".join(lignes) + "\n"
    TEMOIN.write_text(texte, encoding="utf-8")
    print(texte)


if __name__ == "__main__":
    main()
