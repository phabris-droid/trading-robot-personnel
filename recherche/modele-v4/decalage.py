"""Ce que le modèle a le droit de voir à l'instant de décision `t` (00:00 UTC, clôture du jour D).

- prix au comptant et perpétuel : jour D (la bougie vient de clore) ;
- intérêt ouvert et ratios : jour D, dernière mesure à 23 h (l'API publique les donne en direct) ;
- financement : règlements strictement antérieurs à t (voir recherche/financement/filtre.py) ;
- on-chain : jour D-1, car la valeur du jour D n'est publiée que vers 2 à 4 h après la décision.
"""
from __future__ import annotations

import pandas as pd

J = 86_400
RETARD_JOURS = {"prix": 0, "perp": 0, "metriques": 0, "onchain": 1}


def disponible(serie: pd.Series, t: int, source: str) -> pd.Series:
    """`serie` indexée par le début UTC (secondes) de chaque jour ; rend les jours connus à `t`."""
    dernier = t - J * (1 + RETARD_JOURS[source])
    return serie.loc[:dernier]
