"""Socle du réel REMPLI pour les tests qui exercent les AUTRES garde-fous du mode réel
(validation historique, mode autonome, propositions). Le verrou du socle lui-même est testé
dans test_socle_reel.py."""
from pathlib import Path

import yaml

MODELE = Path("deploy/socle_reel.exemple.yaml")


def ecrire_socle_rempli(tmp_path) -> Path:
    donnees = yaml.safe_load(MODELE.read_text(encoding="utf-8"))
    donnees["resultats_essai"] = {
        "trades_fermes": 420, "gain_moyen_r": 0.08, "t": 2.4, "hasard": 0.04,
        "baisse_maximale_usd": 8.0, "gain_annuel_usd": 9.0,
        "gain_positif_avec_frais_doubles": True, "meilleur_que_acheter_garder_btc": True}
    donnees["autorisation"] = {"reel_autorise": True, "autorise_le": "2029-12-31"}
    chemin = tmp_path / "socle_reel.yaml"
    chemin.write_text(yaml.safe_dump(donnees, allow_unicode=True), encoding="utf-8")
    return chemin


def en_reel(settings, tmp_path):
    """Réglages en mode réel, avec un socle rempli : seuls les autres garde-fous décident."""
    return settings.model_copy(update={
        "mode": "live",
        "engine": settings.engine.model_copy(
            update={"socle_path": str(ecrire_socle_rempli(tmp_path))})})
