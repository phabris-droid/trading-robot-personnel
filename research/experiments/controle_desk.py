"""Contrôles « desk quant » de la cassure en 1 jour : survivant, essais multiples, robustesse,
taille d'échantillon, dollars. Analyse seule ; aucun paramètre n'est choisi d'après ces résultats.

    python -m research.experiments.univers          # une fois : télécharge les prix
    python -m research.experiments.controle_desk
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from tradebot.backtest import load_csv
from tradebot.settings import load_settings
from tradebot.strategies.indicators import atr

from research import registre, stats
from research.common import DATA, YEAR, grouper
from research.couts import doubler
from research.experiments.univers import DOSSIER

J = 86_400
DECOUVERTE = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def rejouer(df: pd.DataFrame, p: dict, s, mort: bool = False, suiveur: bool = True,
            chauffe: int = 300) -> list[dict]:
    """Même mécanique que research.simulation.signaux (vérifié à l'identique ci-dessous), une
    position à la fois. `mort` : série arrêtée (délistage), la position ouverte est soldée au dernier
    prix et COMPTÉE ; sinon elle est ignorée, comme dans la confirmation."""
    n = len(df)
    if n <= chauffe:
        return []
    c_ = s.costs.of("binance")
    fee, half, slip = c_.fee_pct / 100, c_.spread_pct / 200, c_.stop_slippage_pct / 100
    regle = s.risk.trailing_stop
    o, h, low, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    close_ts = df["ts"].to_numpy(np.int64) + J
    a = atr(df, s.strategies.atr_period)
    moyenne = a.rolling(p["atr_mean_period"]).mean().to_numpy()
    a = a.to_numpy()
    haut = df["high"].rolling(p["lookback"]).max().shift().to_numpy()
    bas = df["low"].rolling(p["exit_lookback"]).min().shift().to_numpy()
    signal = (a > p["atr_ratio_min"] * moyenne) & (c > haut)
    libre, trades = 0, []
    for i in np.flatnonzero(signal[chauffe - 1:n - 1]) + chauffe - 1:
        if close_ts[i] < libre:
            continue
        stop, cible = c[i] - p["stop_atr"] * a[i], c[i] + p["target_atr"] * a[i]
        entree = o[i + 1] * (1 + half)
        if not stop < entree < cible:
            continue
        r = entree - stop
        courant, meilleur, sortie, j, ouverte = stop, entree, c[-1], n - 1, True
        for k in range(i + 1, n - 1):
            if low[k] <= courant:
                sortie, j, ouverte = min(courant, o[k]) * (1 - slip), k, False
                break
            if h[k] >= cible:
                sortie, j, ouverte = cible, k, False
                break
            if c[k] < bas[k]:
                sortie, j, ouverte = o[k + 1], k, False
                break
            if suiveur:
                meilleur = max(meilleur, c[k])
                if meilleur - entree >= regle.activate_r * r:
                    nouveau = meilleur - regle.trail_r * r
                    if nouveau - courant > 0.1 * r:
                        courant = nouveau
        libre = close_ts[j] if not ouverte else 2 ** 62
        if ouverte and not mort:
            continue
        sortie *= 1 - half
        unit = sortie - entree - (entree + sortie) * fee
        trades.append({"ts": int(close_ts[i]), "exit_ts": int(close_ts[j]), "platform": "binance",
                       "entry": float(entree), "stop": float(stop), "unit": float(unit),
                       "r": float(unit / r)})
    return trades


def series(chemin, fin: int):
    """Découpe aux trous de plus de 3 jours (symbole suspendu puis réutilisé)."""
    df = pd.read_csv(chemin)
    coupes = np.flatnonzero(np.diff(df["ts"].to_numpy()) > 3 * J) + 1
    for a, b in zip([0, *coupes], [*coupes, len(df)], strict=True):
        morceau = df.iloc[a:b].reset_index(drop=True)
        if len(morceau):
            yield morceau, morceau["ts"].iloc[-1] < fin - 7 * J


def annee(ts: int) -> int:
    return pd.Timestamp(ts, unit="s").year


def mesurer(trades: list[dict], s) -> dict:
    r = np.array([t["r"] for t in trades])
    mois = np.array([int(t["ts"] // (30.44 * J)) for t in trades])
    k = min(5, len(r) - 1)
    return {"n": len(r), "moyenne": r.mean(), "sd": r.std(ddof=1), "t": stats.stat_t(r),
            "p": stats.chance_par_blocs(r, mois), "double": np.mean([doubler(t, s)["r"] for t in trades]),
            "sans5": stats.sans_les_meilleurs(r, k), "part5": stats.part_des_meilleurs(r, k)
            if r.sum() > 0 else float("nan")}


def ligne(nom: str, m: dict) -> str:
    part = "gain total négatif" if np.isnan(m["part5"]) else f"{100 * m['part5']:.0f} % du gain"
    return (f"{nom:34s} n={m['n']:5d} moy={m['moyenne']:+.3f} R  t={m['t']:+.2f}  hasard={m['p']:.3f}  "
            f"frais x2={m['double']:+.3f}  sans 5 meilleurs={m['sans5']:+.3f} ({part})")


def drawdown(valeurs) -> float:
    v = np.asarray(valeurs, float)
    return float((np.maximum.accumulate(v) - v).max())


def main():
    s = load_settings(env={})
    p = s.strategies.params("breakout")
    fichiers = sorted(DOSSIER.glob("*.csv"))
    fin = max(int(pd.read_csv(f, usecols=["ts"])["ts"].iloc[-1]) for f in fichiers)
    statuts = pd.read_csv(DOSSIER / "_statuts.txt").set_index("symbole")["statut"].to_dict()
    treize = sorted(c.stem for c in (DATA / "plus").glob("*.csv") if c.stem not in DECOUVERTE)
    debut4 = fin - int(4 * YEAR)

    print("== 0. Le moteur rapide reproduit-il la confirmation ? (attendu 396 trades, +0.090 R)")
    ref = []
    for nom in treize:
        ref += rejouer(grouper(load_csv(DATA / "plus" / f"{nom}.csv"), J), p, s)
    fin_ref = max(int(load_csv(DATA / "plus" / f"{n}.csv")["ts"].iloc[-1]) for n in treize)
    ref = [t for t in ref if t["ts"] >= fin_ref - 4 * YEAR]
    print(ligne("13 cryptos, données horaires", mesurer(ref, s)))

    par_symbole, vol, premiers, morts = {}, {}, {}, set()
    for f in fichiers:
        sym = f.stem
        trades = []
        for morceau, mort in series(f, fin):
            trades += rejouer(morceau, p, s, mort)
        par_symbole[sym] = trades
        d = pd.read_csv(f)
        premiers[sym] = int(d["ts"].iloc[0])
        vol[sym] = d.groupby(pd.to_datetime(d["ts"], unit="s").dt.year)["volume_usdt"].sum().to_dict()
        if int(d["ts"].iloc[-1]) < fin - 7 * J or statuts.get(sym) != "TRADING":
            morts.add(sym)

    print("\n== 1. Biais du survivant")
    print("début de cotation des 13 : " + ", ".join(
        f"{n[:-4]} {pd.Timestamp(premiers[n], unit='s'):%Y-%m}" for n in treize))
    print(f"fenêtre de la confirmation : depuis {pd.Timestamp(debut4, unit='s'):%Y-%m-%d} ; "
          f"tous cotés avant : {all(premiers[n] < debut4 for n in treize)}")

    def fenetre(symboles, depuis=debut4):
        return [t for x in symboles for t in par_symbole.get(x, []) if t["ts"] >= depuis]

    def point_in_time(k: int):
        out = []
        for y in range(2019, annee(fin) + 1):
            tete = sorted((x for x in vol if (y - 1) in vol[x]), key=lambda x: -vol[x][y - 1])[:k]
            out += [t for x in tete for t in par_symbole[x] if annee(t["ts"]) == y]
        return out

    toutes = list(par_symbole)
    print(ligne("13 retenues aujourd'hui, 4 ans", mesurer(fenetre(treize), s)))
    print(ligne("toutes les paires, 4 ans", mesurer(fenetre(toutes), s)))
    print(ligne("  dont encore cotées", mesurer(fenetre([x for x in toutes if x not in morts]), s)))
    print(ligne("  dont délistées", mesurer(fenetre(sorted(morts)), s)))
    pit16 = point_in_time(16)
    print(ligne("16 plus échangées l'an d'avant, 4 ans", mesurer([t for t in pit16 if t["ts"] >= debut4], s)))
    print(ligne("idem 50 plus échangées, 4 ans", mesurer([t for t in point_in_time(50) if t["ts"] >= debut4], s)))

    print("\n== 4a. Par année et par phase (16 plus échangées de l'année d'avant, délistées incluses)")
    btc = pd.read_csv(DOSSIER / "BTCUSDT.csv")
    for y in sorted({annee(t["ts"]) for t in pit16}):
        sel = [t for t in pit16 if annee(t["ts"]) == y]
        b = btc[pd.to_datetime(btc["ts"], unit="s").dt.year == y]
        print(f"{y} : BTC {100 * (b['close'].iloc[-1] / b['open'].iloc[0] - 1):+5.0f} %  "
              f"n={len(sel):4d}  moy={np.mean([t['r'] for t in sel]):+.3f} R")
    au_dessus = dict(zip(btc["ts"] + J, btc["close"] > btc["close"].rolling(200).mean(), strict=True))
    for nom, val in (("BTC au-dessus de sa moyenne 200 j", True), ("BTC en dessous", False)):
        sel = [t for t in pit16 if bool(au_dessus.get(t["ts"])) is val]
        print(ligne(nom, mesurer(sel, s)))
    print(ligne("toutes années 2019-2026", mesurer(pit16, s)))

    print("\n== 4b. Sensibilité (un paramètre à la fois) : 13 cryptos 4 ans | 16 point-in-time")
    grille = {"lookback": [10, 15, 30, 40], "atr_ratio_min": [0.0, 1.0, 1.2], "stop_atr": [1.5, 3.0],
              "target_atr": [3.0, 6.0, 8.0], "exit_lookback": [5, 20]}
    annees_pit = {}
    for y in range(2019, annee(fin) + 1):
        annees_pit[y] = sorted((x for x in vol if (y - 1) in vol[x]), key=lambda x: -vol[x][y - 1])[:16]
    utiles = sorted(set(treize) | {x for v in annees_pit.values() for x in v})
    morceaux = {x: list(series(DOSSIER / f"{x}.csv", fin)) for x in utiles}
    variantes = [(f"{k}={v}", {**p, k: v}, True) for k, vs in grille.items() for v in vs]
    variantes.append(("sans stop suiveur", p, False))
    for nom, q, suiveur in [("RÉGLAGE ACTUEL", p, True), *variantes]:
        tr = {x: [t for m, mort in morceaux[x] for t in rejouer(m, q, s, mort, suiveur)] for x in utiles}
        a = [t["r"] for x in treize for t in tr[x] if t["ts"] >= debut4]
        b = [t["r"] for y, v in annees_pit.items() for x in v for t in tr[x] if annee(t["ts"]) == y]
        print(f"{nom:22s} {np.mean(a):+.3f} R (n={len(a)})  |  {np.mean(b):+.3f} R (n={len(b)})")

    print(f"\n== 3. Essais multiples ({len(variantes)} variantes de sensibilité ajoutées)")
    total = registre.nombre_de_variantes()
    for nom, ech in (("13 cryptos, 4 ans", fenetre(treize)), ("16 point-in-time", pit16)):
        r = [t["r"] for t in ech]
        sr, attendu, proba = stats.sharpe_degonfle(r, total)
        print(f"{nom} : Sharpe par trade {sr:.3f} ; maximum attendu du hasard sur {total} essais "
              f"{attendu:.3f} ; Sharpe dégonflé (probabilité) {proba:.2f}")

    print("\n== 5 et 6. BTC, ETH, SOL (les marchés de l'essai), 4 ans")
    trois = sorted(fenetre(DECOUVERTE), key=lambda t: t["exit_ts"])
    m = mesurer(trois, s)
    print(ligne("BTC+ETH+SOL (servi à trouver)", m))
    par_an = m["n"] / 4
    sd = float(np.std([t["r"] for t in ref], ddof=1))
    besoin = stats.trades_necessaires(sd, 0.09)
    print(f"écart-type {sd:.2f} R ; trades/an sur 3 cryptos : {par_an:.0f} ; pour +0,09 R : {besoin} "
          f"trades = {besoin / par_an:.0f} ans ; 100 trades = {100 / par_an:.1f} ans ; "
          f"erreur type après 1 an : {sd / np.sqrt(par_an):.2f} R")
    print(f"baisse maximale cumulée : {drawdown(np.cumsum([0] + [t['r'] for t in trois])):.1f} R")
    for nom, val in (("mesuré sur ces 3 (optimiste)", m["moyenne"]), ("au taux de la confirmation", 0.09),
                     ("à l'univers sans biais", float(np.mean([t["r"] for t in pit16 if t["ts"] >= debut4])))):
        print(f"gain attendu par an, 100 $ à 1 % de risque, {nom} : {val * par_an:+.1f} $")
    b = btc[btc["ts"] >= debut4]
    cagr = (b["close"].iloc[-1] / b["open"].iloc[0]) ** (1 / 4) - 1
    creux = float((1 - b["close"] / b["close"].cummax()).max())
    print(f"acheter et garder BTC sur la même période : {100 * cagr:+.0f} % par an (soit {100 * cagr:+.0f} $ "
          f"pour 100 $), baisse maximale {100 * creux:.0f} %")


if __name__ == "__main__":
    main()
