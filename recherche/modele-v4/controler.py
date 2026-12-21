"""Contrôle des données téléchargées : couverture, trous, valeurs aberrantes, empreintes. Aucun
calcul de stratégie.

    python recherche/modele-v4/controler.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[3] / "donnees_5_ans" / "nouvelles"
J = 86_400
ANNEES = range(2020, 2025)


def jours_prix(f: Path) -> pd.DataFrame:
    d = pd.read_csv(f)
    d.index = pd.to_datetime(d["ts"], unit="s")
    return d


def trous(index: pd.DatetimeIndex) -> int:
    return 0 if len(index) < 2 else (index[-1] - index[0]).days + 1 - len(index.normalize().unique())


def actif(base: str, connus: set[str]) -> str | None:
    b = base.lower()
    return next((x for x in (b, f"{b}_eth") if x in connus), None)


def main():
    spot = {f.stem: jours_prix(f) for f in sorted((RACINE / "prix").glob("*.csv"))}
    fin = pd.Timestamp("2024-12-25")
    print(f"PRIX : {len(spot)} paires, {min(d.index[0] for d in spot.values()):%Y-%m-%d} -> "
          f"{max(d.index[-1] for d in spot.values()):%Y-%m-%d} ; arrêtées avant fin 2024 : "
          f"{sum(d.index[-1] < fin for d in spot.values())}")
    t = [trous(d.index) for d in spot.values()]
    var = pd.concat([d["close"].pct_change() for d in spot.values()])
    print(f"  paires avec trous : {sum(x > 0 for x in t)} (jours manquants {sum(t)}) ; séances > +300 % : "
          f"{int((var > 3).sum())} ; < -80 % : {int((var < -0.8).sum())} ; volume nul : "
          f"{int(sum((d['volume_usdt'] == 0).sum() for d in spot.values()))} jours ; prix <= 0 : "
          f"{int(sum((d[['open', 'high', 'low', 'close']] <= 0).any(axis=1).sum() for d in spot.values()))}")

    # univers de la règle : 16 paires les plus échangées de l'année précédente
    vol = pd.DataFrame({s: d["volume_usdt"].groupby(d.index.year).sum() for s, d in spot.items()})
    univers = {a: list(vol.loc[a - 1].dropna().nlargest(16).index) for a in ANNEES}
    total = sum(len(spot[s].loc[str(a)]) for a, v in univers.items() for s in v if len(spot[s].loc[str(a):str(a)]))
    print(f"UNIVERS de la règle 2020-2024 : {len({s for v in univers.values() for s in v})} paires, "
          f"{total} jours-crypto")

    def couverture(jours_de) -> str:
        out = []
        for a, v in univers.items():
            ok = tot = 0
            for s in v:
                ref = spot[s].index[spot[s].index.year == a].normalize()
                tot += len(ref)
                ok += len(ref.intersection(jours_de(s)))
            out.append(f"{a} {ok / max(tot, 1):4.0%}")
        return "  ".join(out)

    def perp_de(dossier: str, s: str) -> pd.DataFrame | None:
        for nom in (s, f"1000{s}"):
            f = RACINE / dossier / f"{nom}.csv"
            if f.exists():
                return pd.read_csv(f)
        return None

    for nom, dossier in (("financement", "funding"), ("perpétuel (base)", "perp"),
                         ("intérêt ouvert", "metriques")):
        tables = {f.stem: pd.read_csv(f) for f in sorted((RACINE / dossier).glob("*.csv"))}
        idx = {}
        for s, d in tables.items():
            temps = pd.to_datetime(d["jour"]) if "jour" in d else pd.to_datetime(d["ts"], unit="s")
            idx[s] = pd.DatetimeIndex(temps).floor("D").unique().sort_values()
        print(f"{nom.upper()} : {len(tables)} contrats, {min(i[0] for i in idx.values()):%Y-%m-%d} -> "
              f"{max(i[-1] for i in idx.values()):%Y-%m-%d} ; arrêtés avant fin 2024 : "
              f"{sum(i[-1] < fin for i in idx.values())} ; jours manquants : {sum(trous(i) for i in idx.values())}")
        if dossier == "funding":
            x = pd.concat([d["taux"] for d in tables.values()])
            print(f"  |taux| > 1 % par règlement : {int((x.abs() > 0.01).sum())} sur {len(x)} ; extrêmes "
                  f"{x.min():+.2%} / {x.max():+.2%}")
        if dossier == "perp":
            ecarts = []
            for s, d in spot.items():
                for nom_p, k in ((s, 1), (f"1000{s}", 1000)):
                    if nom_p in tables:
                        p = tables[nom_p].set_index("ts")["close"]
                        e = (p / (d.set_index("ts")["close"] * k) - 1).dropna()
                        ecarts.append(e)
                        break
            e = pd.concat(ecarts)
            print(f"  base : médiane {e.median():+.3%} ; |base| > 10 % : {int((e.abs() > 0.1).sum())} "
                  f"jours sur {len(e)} (symbole réutilisé ou contrat arrêté)")
        if dossier == "metriques":
            x = pd.concat(tables.values())
            saut = pd.concat([d["oi"] / d["oi"].shift() for d in tables.values()])
            print(f"  intérêt ouvert nul : {int((x['oi'] <= 0).sum())} ; multiplié par plus de 10 en un "
                  f"jour : {int((saut > 10).sum())} ; ratios vides : " + ", ".join(
                      f"{c} {x[c].isna().mean():.1%}" for c in ("gros_positions", "comptes", "preneurs")))
        noms = set(tables)
        print("  couverture de l'univers : " + couverture(
            lambda s, idx=idx, noms=noms: next((idx[n] for n in (s, f"1000{s}") if n in noms),
                                               pd.DatetimeIndex([]))))

    for f in sorted((RACINE / "onchain").glob("*.csv")):
        d = pd.read_csv(f, parse_dates=["jour"]).dropna()
        par = {a: g.set_index("jour")["valeur"].sort_index() for a, g in d.groupby("actif")}
        manq = sum(trous(g.index) for g in par.values())
        ratio = pd.concat([g / g.rolling(30, min_periods=10).median().shift() for g in par.values()])
        extra = f" ; <= 0 : {int((d['valeur'] <= 0).sum())} ; > 10 x médiane 30 j : {int((ratio > 10).sum())}"
        if f.stem == "CapMVRVCur":
            extra += f" ; MVRV > 20 : {int((d['valeur'] > 20).sum())}"
        connus = set(par)
        print(f"{f.stem} : {len(par)} actifs, {d['jour'].min():%Y-%m-%d} -> {d['jour'].max():%Y-%m-%d} ; "
              f"arrêtés avant fin 2024 : {sum(g.index[-1] < fin for g in par.values())} ; jours manquants : {manq}{extra}")
        print("  couverture de l'univers : " + couverture(
            lambda s, par=par, connus=connus: par[a].index if (a := actif(s[:-4], connus)) else pd.DatetimeIndex([])))

    manifeste = {str(f.relative_to(RACINE)).replace("\\", "/"): hashlib.sha256(f.read_bytes()).hexdigest()
                 for f in sorted(RACINE.rglob("*.csv"))}
    Path(__file__).with_name("MANIFESTE_DONNEES.json").write_text(
        json.dumps(manifeste, indent=0), encoding="utf-8")
    print(f"MANIFESTE : {len(manifeste)} fichiers")


if __name__ == "__main__":
    main()
