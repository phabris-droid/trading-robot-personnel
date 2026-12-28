from pathlib import Path

import pytest
from tradebot.settings import load_settings

RACINE = Path(__file__).resolve().parents[2]      # racine du dépôt (là où se trouve config/)


@pytest.fixture
def reglages(monkeypatch):
    monkeypatch.chdir(RACINE)                      # les programmes lisent config/config.yaml
    return load_settings(RACINE / "config" / "config.yaml", env={})
