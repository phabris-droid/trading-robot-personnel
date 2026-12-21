# Modèle v4 — Conclusion (étape 4)

**Rejeté.** Aucune des 4 configurations ne passe les 8 critères écrits avant le calcul
(détail : `RESULTAT.md`). Fin de la recherche, aucune variante.

- Rien n'est proposé pour l'essai à blanc : le modèle n'a pas de pouvoir de prédiction (pente de
  calibration −0,10, Brier moins bon que la constante, p corrigée 1,0).
- `docs/CRITERES_ESSAI_A_BLANC.md`, le robot en ligne, ses stratégies et ses réglages : inchangés.
- 2025-2026 : jamais lu dans cette recherche.
- Limites : 3 années de test, 364 trades ; licence Coin Metrics non commerciale.

## Reproductibilité
Empreintes sha256 du plan, du code, des données consolidées (manifeste), des jeux de signaux, des
résultats et des modèles ajustés : `resultats/EMPREINTES.json` (versions des bibliothèques, graine
20261221, commits du plan `ce131b4` et des résultats `ac96641`). Pour rejouer : télécharger avec
`telecharger.py` puis `telecharger_contrats.py`, puis `constituer.py` (puis `constituer.py 3`) et `entrainer.py`.
