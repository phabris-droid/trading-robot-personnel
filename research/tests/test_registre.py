import json
from pathlib import Path

import pytest

from research import registre

DOSSIER = Path(registre.__file__).resolve().parent


def test_chaque_essai_est_complet_et_unique():
    essais = registre.charger()
    assert len(essais) >= 12
    assert len({e["id"] for e in essais}) == len(essais)
    for e in essais:
        assert registre.CLES <= set(e), e["id"]
        assert e["variantes_nouvelles"] >= 0 and e["resultat"] and e["decision"]


def test_le_nombre_de_variantes_est_celui_annonce():
    # 114 hypothèses nouvelles : c'est ce nombre qui corrige les p-values (research.stats.p_corrigee)
    assert registre.nombre_de_variantes() == 114


def test_les_sources_dans_le_depot_existent():
    for e in registre.charger():
        for morceau in e["source"].replace(" (hors dépôt)", "").split(","):
            nom = morceau.strip()
            if nom.startswith("essai_a_blanc") or " " in nom:
                continue                                # programmes hors dépôt
            chemin = DOSSIER / nom if nom.startswith("experiments") else DOSSIER.parent / nom
            assert chemin.exists(), f"{e['id']} : {nom} introuvable"


def test_ajouter_refuse_un_doublon_et_les_champs_manquants(tmp_path):
    fichier = tmp_path / "r.jsonl"
    fichier.write_text("", encoding="utf-8")
    essai = {"id": "X1", "date": "2027-01-01", "famille": "f", "description": "d",
             "variantes_nouvelles": 2, "source": "s", "resultat": "r", "decision": "d"}
    registre.ajouter(essai, fichier)
    assert registre.nombre_de_variantes(registre.charger(fichier)) == 2
    with pytest.raises(ValueError):
        registre.ajouter(essai, fichier)
    with pytest.raises(ValueError):
        registre.ajouter({"id": "X2"}, fichier)
    assert len(fichier.read_text(encoding="utf-8").splitlines()) == 1
    json.loads(fichier.read_text(encoding="utf-8").splitlines()[0])
