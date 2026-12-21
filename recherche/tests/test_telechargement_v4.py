import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "telecharger", Path(__file__).parents[1] / "modele-v4" / "telecharger.py")
telecharger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(telecharger)


def test_un_nom_sans_date_est_ignore():
    jusqu_a = telecharger.jusqu_a
    assert not jusqu_a("x/metrics/ABC/ABC-metrics.zip", "2024-12-31")
    assert jusqu_a("x/ABC-metrics-2024-12-31.zip", "2024-12-31")
    assert not jusqu_a("x/ABC-metrics-2025-01-01.zip", "2024-12-31")
    assert jusqu_a("x/ABC-1d-2024-12.zip", "2024-12")
    assert not jusqu_a("x/ABC-1d-2024-12.zip.CHECKSUM", "2024-12")
