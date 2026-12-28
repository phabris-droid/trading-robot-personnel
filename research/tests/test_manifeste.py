import hashlib

from research.manifeste import decrire, manifeste


def _csv(chemin, ts):
    lignes = ["ts,close_ts,open,high,low,close,volume"]
    lignes += [f"{t},{t + 3600},1,2,0.5,1.5,10" for t in ts]
    chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def test_decrire_compte_trous_et_doublons(tmp_path):
    f = tmp_path / "x.csv"
    _csv(f, [0, 3600, 7200, 7200, 7200 + 2 * 86_400])
    d = decrire(f)
    assert d["lignes"] == 5 and d["premiere_bougie"] == 0 and d["doublons"] == 1
    assert d["trou_max_jours"] == 2.0
    assert d["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()


def test_manifeste_parcourt_le_dossier_et_plus(tmp_path):
    (tmp_path / "plus").mkdir()
    _csv(tmp_path / "a.csv", [0, 3600])
    _csv(tmp_path / "plus" / "b.csv", [0, 3600])
    assert set(manifeste(tmp_path)) == {"a.csv", "plus/b.csv"}
