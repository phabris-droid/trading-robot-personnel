## Ce que change cette pull request
<!-- En français, en une ou deux phrases -->

## Contrôles (à cocher)
- [ ] `python -m pytest -q` passe entièrement
- [ ] Aucune stratégie, aucun indicateur, aucun réglage de signal modifié (sinon : validation écrite du propriétaire)
- [ ] Les positions déjà ouvertes restent gérées (stops, sorties) ; les verrous ne bloquent que les NOUVELLES entrées
- [ ] Aucun secret dans le code, les logs ou les messages Telegram ; `.env` non touché
- [ ] Tout nouveau paramètre est dans `config/config.yaml` et validé par `settings.py`
- [ ] Un bug corrigé = un test de non-régression
- [ ] Documentation mise à jour si le comportement change

## Risque et retour arrière
<!-- Que se passe-t-il si c'est mauvais ? Comment revenir en arrière ? (voir docs/EXPLOITATION.md) -->
