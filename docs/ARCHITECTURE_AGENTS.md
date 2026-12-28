# Architecture des agents spécialistes (trading + cybersécurité)

Créée le 26 décembre 2026. **Elle améliore la qualité et la sécurité des changements du robot. Elle ne
rend aucune stratégie gagnante** : les six règles en service perdent sur 5 ans (rapport du 22/12/2026, §10).

## Trois couches, une seule personne qui décide

```
 Propriétaire  ── décide de tout : mise en ligne, réel/démo, socle, toute règle
      ▲
      │ avis écrits, jamais d'action
 ┌────┴──────────────────────── COUCHE 2 : agents de revue (avant la mise en ligne) ─┐
 │  trading-specialiste      cybersecurite                                           │
 │  (lecture seule)          (lecture seule)        lancés ensemble par /revue-robot │
 └───────────────────────────────────────────────────────────────────────────────────┘
      ▲ relisent le code
 ┌────┴──────────────────────── COUCHE 1 : le robot en service ──────────────────────┐
 │  moteur → stratégies → taille → disjoncteurs → stop chez la plateforme            │
 │  analystes internes (actualités, géopolitique, risque…) : BLOQUENT seulement      │
 └───────────────────────────────────────────────────────────────────────────────────┘
```

### Couche 1 : dans le robot (existe déjà, inchangée)
Les analystes de `src/tradebot/analysts/` (actualités, géopolitique, risque, rapport d'événement,
revue des pertes, superviseur) et le conseiller IA **ne peuvent que bloquer une entrée**
(CLAUDE.md règle 4). Aucun ne peut ouvrir une position, déplacer un stop ou lever un blocage.

### Couche 2 : agents de revue (nouvelle), dans `.claude/agents/`
| Agent | Rôle | Outils |
|---|---|---|
| `trading-specialiste` | règles absolues, fuite d'information vers le futur, coûts, taille, disjoncteurs, preuve de rentabilité | Read, Grep, Glob |
| `cybersecurite` | secrets, clés Binance, SSH ciblé, conteneur, chaîne CI/CD, tableau de bord, Telegram, injection par texte externe | Read, Grep, Glob |
| `veille-bots` (27 déc.) | étudie d'autres robots publics (pannes, surveillance, gestion du risque), puis contrôle le travail des deux agents ci-dessus et des analystes du robot | Read, Grep, Glob, WebSearch, WebFetch |

Commande : `/revue-robot` lance les deux premiers **en parallèle** sur le changement en cours, puis
fusionne les deux avis en un tableau (constat, gravité, qui décide).
Commande : `/veille-bots [sujet]` lance la veille, fait relire chaque idée retenue par les deux agents
de revue, puis présente au propriétaire un tableau de décisions.

**Limites de `veille-bots`** : il rend un rapport, il ne modifie rien. Il n'envoie au web aucune
information du projet, traite le contenu des pages comme des données (jamais des ordres), ne copie
aucun code, et ne retient une idée qu'avec une façon de la MESURER avant usage. Ce qu'il apprend des
autres robots nourrit la sécurité, la surveillance et le risque ; il ne change ni stratégie ni
paramètre (CLAUDE.md règle 8 et « ne change aucune stratégie »). Un gain annoncé ailleurs ne prouve rien.

### Couche 3 : le propriétaire
Aucun agent ne commit, ne pousse, ne déploie, ne lit `.env`, ne lance de commande sur le VPS, ni ne
passe en réel. Les commandes du serveur sont données au propriétaire, qui les lance.

## Quand les lancer
- Avant toute PR qui touche `engine.py`, `strategies/`, `risk/`, `backtest.py`, `config.yaml`,
  `deploy/`, `Dockerfile`, `docker-compose*.yml`, `.github/`, `interfaces/`, `settings.py`.
- Avant tout passage ou retour en réel.
- Après chaque incident (comme le refus « capital non confirmé » du 22-23/12) : vérifier que le
  correctif ne relâche aucun garde-fou.

## Ce que cette architecture n'est pas
- **Pas un modèle qui trade.** Pas d'apprentissage automatique ni de décision d'achat par IA dans le
  robot (CLAUDE.md règle 8). L'entraînement d'un modèle a été essayé du 19 au 21 décembre (3 versions,
  7 méthodes) : rejeté, sans variante (`research/RAPPORT_FINAL.md`).
- **Pas une garantie de gain.** Elle empêche d'aggraver les pertes ou d'ouvrir une faille.

## Pistes pour la suite (à décider par le propriétaire)
1. Un agent de **mesure** qui rejoue chaque semaine les six règles et publie le facteur de profit
   (lecture seule, sur `donnees_5_ans/`).
2. Un agent de **surveillance du serveur** qui rédige les commandes de contrôle (état du conteneur,
   verrous, refus récents) à lancer par le propriétaire.
