# Rapport détaillé du projet tradebot — 22 décembre 2026

Document de situation pour le propriétaire. Il décrit ce qui existe, ce qui fonctionne, ce qui ne
fonctionne pas, et ce qu'il reste à décider. Les chiffres viennent des tests, des journaux du robot et
des résultats de recherche du dossier ; quand une information n'a pas pu être vérifiée, c'est écrit.

---

## 1. Verdict en dix lignes

1. **Le robot est bien construit et bien protégé.** Stops chez la plateforme, ordres incertains
   retrouvés et jamais renvoyés, décisions sur bougies clôturées, pauses automatiques, journaux
   séparés démo/réel, configuration validée strictement.
2. **La chaîne de mise en ligne est solide** : 677 tests, couverture 89 %, contrôle de secrets,
   analyse de vulnérabilités, image signée, déploiement avec retour arrière.
3. **La stratégie n'a pas prouvé qu'elle gagne de l'argent.** Sur 5 ans, les six couples
   marché-stratégie réellement utilisés par le robot ont un facteur de profit inférieur à 1
   (BTC 0,72 · ETH 0,95 · SOL 0,76 · EURUSD 0,83 · GBPUSD 0,96 · GOLD 0,98). Un facteur inférieur à 1
   veut dire : sur la durée, le robot perd un peu.
4. **Le pipeline V3 sur 5 ans n'admet aucun couple** (0 sur 18).
5. **Toutes les pistes de recherche testées ont été rejetées** (138 variantes au registre, dont le
   modèle v4 le 21 décembre). Ce n'est pas un échec de méthode : c'est un résultat honnête.
6. **Le robot est en mode réel depuis le 14 décembre**, à votre demande, avant que l'essai à blanc
   n'ait atteint ses critères. Le mode autonome est activé et le garde-fou « socle » n'existe pas.
   **Mais** le verrou `require_admissible` est actif dans la version en ligne : aucun des 18
   couples n'étant admis par le pipeline V3, le robot ne peut en principe ouvrir aucune position
   réelle (voir 5.1 B).
7. **Il ne gère que 48 $ sur Binance et 0 $ sur Capital.com** : trois marchés sur six ne peuvent pas
   trader, et les frais pèsent lourd sur de petites positions.
8. **Deux secrets ont été collés dans la conversation** (clé Binance, jeton Telegram) : ils doivent
   être considérés comme compromis tant qu'ils ne sont pas révoqués.
9. **Une disparition d'argent sur le Spot Binance n'est pas expliquée.**
10. **Ne comptez pas sur ce robot comme revenu.** C'est une expérience bien outillée, pas une
    machine à gagner.

---

## 2. Ce qu'est le projet

Robot de trading 24 h/24 sur bougies d'une heure :
- **Binance spot** : BTCUSDT, ETHUSDT, SOLUSDT, achat seul, sans levier.
- **Capital.com (CFD)** : EURUSD, GBPUSD, GOLD, achat et vente.
- Serveur : VPS LWS 213.156.135.38 (partagé avec d'autres sites), Docker, tableau de bord HTTPS
  (mon-tradebot.ivoya-ci.com), commandes Telegram.

### Les six règles réellement en service (config/config.yaml)

| Marché | Stratégie | Idée |
|---|---|---|
| BTCUSDT | cassure (breakout) | acheter quand le prix dépasse son plus haut des 20 dernières **bougies d'1 h** |
| ETHUSDT | tendance (EMA) | moyennes mobiles 20/50, filtre 200, ADX ≥ 20 |
| SOLUSDT | retour à la moyenne | acheter après une forte baisse (RSI 14 < 30, bandes de Bollinger) |
| EURUSD | retour à la moyenne | idem, achat et vente |
| GBPUSD | tendance (EMA) | idem ETH, achat et vente |
| GOLD | cassure (breakout) | idem BTC, achat et vente |

### Les freins de risque configurés
- 1 % du capital risqué par trade, position plafonnée à 25 % du capital.
- Perte maximale : 3 % par jour, 6 % par semaine (pause jusqu'au lundi), 10 % de baisse depuis le plus
  haut (pause des entrées), plancher à 20 % (pause sans reprise automatique).
- Taille réduite quand le compte baisse (−5 % → ×0,75 ; −10 % → ×0,5).
- Stratégie suspendue après une baisse de 10 R.
- Au plus 4 positions ouvertes, 10 trades par jour ; BTC, ETH et SOL comptent comme un seul pari
  (risque de groupe 2 %).
- Stop suiveur après un gain de 1 R.
- Analystes : actualités (flux RSS, calendrier), financier, géopolitique, IA Claude en mode « ombre »
  (avis enregistré, sans blocage). Ils peuvent seulement **bloquer** une entrée, jamais en ouvrir une.

### Taille
- Environ 10 000 lignes de code, 7 900 lignes de tests, 677 tests dans `tests/`.
- Dossiers de recherche séparés (`research/`, `recherche/`) avec leurs propres tests.

---

## 3. État en ligne au 22 décembre 2026

- Version déployée : V3 (revue quant), commit `92f62b6` sur `prod`, déployée à 08:38 UTC.
- Le robot a redémarré à 09:23 UTC, en **MODE RÉEL**, avec le mode **autonome activé**.
- `/statut` : « Mode LIVE — actif », aucune cause de pause, 0 position ouverte.
- Soldes : Binance Spot 48,42 $ ; Capital.com 0,00 $.
- Aucun trade, aucun ordre dans les journaux depuis le redémarrage.
- Le premier démarrage a été mis en pause par une poussière de BTC (0,00004119) inconnue ; vous l'avez
  convertie, puis le robot a repris.
- Essai à blanc (VPS) : 0 trade ; il faut 100 trades et 12 mois pour le point d'étape, 400 trades ou le
  31 décembre 2029 pour le point final.

---

## 4. Points forts

### 4.1 Sécurité des ordres (le plus important quand il y a de l'argent réel)
- Aucune position sans stop posé chez la plateforme ; si le stop ne peut pas être posé, la position
  est fermée aussitôt.
- Un ordre au statut incertain n'est jamais renvoyé : il est recherché par identifiant client.
- Décisions uniquement sur bougies clôturées ; au redémarrage, la dernière bougie vue n'est pas tradée.
- Une erreur sur un marché ou une plateforme n'empêche pas la gestion des autres.
- Le robot refuse d'acheter quand il trouve sur le Spot un avoir qu'il n'a pas acheté lui-même
  (cela s'est produit le 22 décembre : protection confirmée en conditions réelles).
- Un dépôt ou un retrait n'est pas compté comme un gain ou une perte (« ni gain ni perte », visible dans
  les journaux du 22 décembre).

### 4.2 Qualité du code et de la livraison
- 677 tests, couverture 89 % (seuil 85 %), vérification que chaque test est rattaché à un domaine.
- Chaîne de contrôle : recherche de secrets sur tout l'historique, analyse du code, typage,
  dépendances vulnérables, versions figées avec empreintes, durcissement du conteneur, analyse de
  vulnérabilités de l'image (Trivy), inventaire des composants (SBOM), attestation de provenance signée.
- Déploiement automatique avec retour arrière si le robot ne démarre pas.
- Journaux démo et réel dans deux fichiers séparés ; le `.env` ne quitte jamais le serveur.

### 4.3 Honnêteté de la recherche
- Registre des essais : 138 variantes comptées, avec correction du hasard (p corrigée). On ne retient
  pas un résultat qui n'est bon que parce qu'on a essayé beaucoup de choses.
- Critères de l'essai à blanc **gelés avant** de regarder les résultats (effectifs le 22/12/2026).
- Le modèle v4 a été rejeté proprement (calibration nulle, hasard battu seulement à 83-87 %), sans
  variante de rattrapage. 2025-2026 n'ont jamais été lus.
- Les licences des données sont notées (Coin Metrics : usage non commercial).

### 4.4 Discipline du propriétaire
- Le cahier des charges prime sur le code ; rien hors cahier des charges sans votre validation.
- Les mises en ligne et les pushes passent par votre accord explicite.

---

## 5. Points faibles et risques, par gravité

### 5.1 Graves

**A. La stratégie n'est pas démontrée rentable.**
- Test sur 5 périodes de 12 mois, frais compris : aucun des 6 couples n'est rentable (facteurs de profit
  de 0,72 à 0,98).
- Simulation du robot entier sur 4 ans avec 100 $ par plateforme : Binance environ −4 $ par an,
  Capital.com environ +2,9 $ par an (surtout l'or). Ce dernier chiffre n'a pas de test de chance :
  il peut être dû au hasard.
- Les frais aller-retour représentent 0,16 R sur BTC, 0,12 sur ETH, 0,11 sur SOL : ils mangent une
  grande part de l'avantage éventuel.
- Le verdict « OK » obtenu sur 12 mois pour EURUSD et GOLD ne tient pas sur les autres années.

**B. Le robot est en réel sans que les critères soient atteints.**
- C'est votre décision du 14 décembre, prise en connaissance de cause, et confirmée le 22.
- Le mode autonome est activé et il n'existe **aucun garde-fou « socle »** (le fichier
  `PROMPT_SECURITE_REEL.md` n'a jamais été implémenté, à votre demande).
- **Correction (22/12, après relecture du code) :** le verrou `require_admissible` est **actif** dans la
  version en ligne (`config.yaml` de `prod`, `92f62b6`). En réel, `engine.py` (`_strategy_block`,
  appelé par `_engine_checks`, y compris pour l'ouverture forcée) refuse toute entrée si le pipeline V3
  ne marque pas le couple « ADMISSIBLE », et refuse aussi si le rapport du pipeline est absent.
  Comme 0 couple sur 18 est admis, **le robot ne devrait ouvrir aucune position réelle aujourd'hui**.
  Ce blocage est pourtant peu visible : il n'apparaît ni dans `/statut` ni dans la bannière du tableau
  de bord. À confirmer par un test dédié (étape 2 de la mission « sécurité du réel »).

**C. Secrets exposés.**
- Une clé Binance et un jeton Telegram ont été collés dans la conversation. Tant qu'ils ne sont pas
  révoqués, quelqu'un qui les aurait obtenus pourrait agir avec.
- Le `.env` du VPS contient deux copies de secours (`.env.sauvegarde`, `.env.avant-demo`) à supprimer.

**D. Argent disparu du Spot Binance, non expliqué.**
- L'argent « était sur Spot et en est parti tout seul ». Causes possibles : placement automatique sur
  Earn, conversion, ordre, ou retrait par un tiers. L'historique de Binance n'a pas encore été examiné
  avec moi. Cela doit être éclairci avant d'ajouter de l'argent.

### 5.2 Importantes

**E. Capital trop faible pour le mécanisme.**
- 48 $ sur Binance, 0 $ sur Capital.com. Positions d'au plus 12 $ (25 % du capital) ; les gains
  attendus se comptent en centimes, les frais fixes et les tailles minimales pèsent.
- Capital.com à 0 : trois marchés sur six (EURUSD, GBPUSD, GOLD) ne peuvent pas trader.

**F. Aucune preuve de fonctionnement en réel.**
- Zéro trade fermé, zéro ordre passé. Les trois points « à vérifier le jour 1 » du cahier des charges
  (champs de l'API Capital.com, recherche d'un OCO par identifiant client sur Binance, passage réel du
  stop OCO) ne sont validés que par la démo, pas par un trade réel.

**G. Accès au serveur.**
- Connexion SSH en `root` avec mot de passe, serveur partagé avec ivoya et misika (décision du
  8 décembre). Un compromis d'un autre site ou un mot de passe deviné toucherait le robot.

**H. Fréquence des trades.**
- Je vous ai dit que la règle donnait un signal « tous les 2 à 3 jours » : ce chiffre venait d'une
  règle de recherche sur bougies **journalières**, pas du robot en service (voir section 8).
- **Mesurée le 22/12/2026 (section 10) :** les six règles en service donnent environ **43 entrées par
  mois** (BTC 12, GOLD 18, EURUSD 5, GBPUSD 3, SOL 3, ETH 2), soit plus d'une par jour, avant les
  plafonds du moteur. Et **aucune des six ne gagne** sur 5 ans : si les verrous du réel étaient levés,
  le robot trade souvent et perd souvent.

### 5.3 Moyennes et dette

- **Pipeline de mise en ligne fragile pendant la journée du 22/12** : faux positifs du contrôle de
  secrets, cache de construction périmé, erreur passagère du registre d'images. Tout est corrigé, avec
  3 essais pour l'envoi, mais ces réglages sont à surveiller.
- **Liste des domaines de test maintenue à la main** : un nouveau fichier de test oublié fait échouer le
  contrôle (cela s'est produit).
- **Nombreuses branches de recherche** (modele-v4, sources, données, revue-quant, gel-critères) à ranger.
- **Dépendance à des données de tiers** : calendrier économique non officiel, flux RSS sans garantie,
  données Coin Metrics sous licence non commerciale.
- **Essais à blanc multiples** (minute, pistes or/ETH, seconde) lancés sur un VPS partagé : à clore ou
  à regrouper pour ne pas brouiller le critère gelé.
- **Mémoire de l'assistant en retard** sur certains points (branche modèle v4 désormais poussée).

---

## 6. Rentabilité : ce qu'on sait et ce qu'on ne sait pas

| Question | Réponse |
|---|---|
| Le robot a-t-il gagné de l'argent en réel ? | Non : 0 trade. |
| Les règles actuelles étaient-elles rentables sur 5 ans ? | Non (facteurs de profit 0,72 à 0,98). |
| Le modèle d'apprentissage les améliore-t-il ? | Non, rejeté ; et interdit dans le robot (règle 8). |
| Quelle est l'espérance honnête ? | Zéro ou légèrement négative, avant tout hasard favorable. |
| Pourquoi garder le robot ? | Comme expérience encadrée, pour mesurer en conditions réelles sur un petit capital. |

Référence, sans conseil : sur 2022-2024, détenir du BTC a rapporté +102,5 $ pour 100 $ mais avec une
baisse maximale de 69,1 $. Cela montre qu'un gain n'est pas la même chose qu'un gain **sans risque**.

---

## 7. Recommandations, dans l'ordre

1. **Éclaircir l'historique Binance** (transactions, ordres, autorisations de la clé) avant de remettre
   de l'argent.
2. **Révoquer la clé Binance et le jeton Telegram** collés dans la conversation ; recréer la clé avec :
   adresse IP limitée à 213.156.135.38, « Trading Spot » coché, « Retraits » décoché.
3. **Supprimer les copies du `.env`** sur le VPS une fois tout confirmé.
4. **Décider du mode autonome** : le laisser actif revient à laisser le robot entrer seul. Le repasser
   en validation manuelle ne coûte rien et réduit le risque.
5. **Décider du réel** : revenir en démo jusqu'au point d'étape (100 trades et 12 mois), ou accepter de
   perdre les 48 $ comme coût d'apprentissage.
6. **Faire écrire le garde-fou « socle »** (aucune entrée en réel si le socle est absent ou non rempli),
   avec tests, si vous voulez que le réel reste actif.
7. **Mesurer la fréquence réelle des signaux** des six règles sur l'historique, pour savoir à quoi
   s'attendre.
8. **Choisir le capital de Capital.com** : le financer, ou ne pas compter ces trois marchés.
9. **Passer à une connexion SSH par clé** et retirer le mot de passe `root`.
10. **Ne rien changer à la stratégie** sans nouveau cahier des charges et nouvelle période de test.

---

## 8. Corrections à mes réponses précédentes

Pendant la session, j'ai donné quatre informations inexactes ou incomplètes. Les voici corrigées.

1. **Règle de cassure.** J'ai dit que le robot achète sur une « cassure sur 20 jours ». C'est faux pour
   le robot en ligne : sa règle de cassure regarde les **20 dernières bougies d'1 h** (20 heures). Les
   « 20 jours » viennent d'une règle de recherche sur bougies journalières.
2. **Les chiffres « +7,6 $ par an » et « 45-48 % de trades gagnants ».** Ils décrivent la règle de
   recherche journalière, pas les six règles en service. Pour le robot réel, les tests sur 5 ans donnent
   des facteurs de profit inférieurs à 1, donc une espérance nulle ou négative.
3. **« Un signal tous les 2 à 3 jours ».** Même origine : la vraie fréquence n'a pas été mesurée. ETH et
   GBPUSD suivent la tendance, SOL et EURUSD achètent après une baisse : ce n'est pas seulement de la
   cassure.

4. **Le verrou « non admissible ».** Plus haut dans la session, et dans la première version de ce
   rapport, j'ai écrit que `require_admissible` était désactivé et que le robot entrerait seul dès
   qu'une règle donnait un signal. C'est faux pour la version en ligne : il est actif (voir 5.1 B).
   Je m'appuyais sur une note de décembre qui décrivait l'ancienne version.

Autre correction : le chiffre de l'essai à blanc est **400 trades** (100 seulement pour décider
d'abandonner ou de continuer), comme l'écrit `docs/CRITERES_ESSAI_A_BLANC.md`.

---

## 9. Annexe : chiffres de référence

- Tests : 677 dans `tests/` ; couverture 89 % (nov. 2026), seuil 85 %.
- Registre de recherche : 138 variantes ; modèle v4 : rejeté (p corrigée 1,0, pente de calibration −0,10).
- Test 5 ans (19/12/2026) : facteurs de profit BTC 0,72 · ETH 0,95 · SOL 0,76 · EURUSD 0,83 · GBPUSD 0,96
  · GOLD 0,98.
- Frais aller-retour en fraction du risque : BTC 0,16 · ETH 0,12 · SOL 0,11 · EURUSD 0,06 · GBPUSD 0,04
  · GOLD 0,02.
- Simulation robot entier sur 4 ans, 100 $ par plateforme : Binance −4 $/an ; Capital.com +2,9 $/an.
- Règle de recherche journalière (non utilisée en ligne) : +22,7 $ sur 2022-2024, soit environ +7,6 $/an.
- Soldes au 22/12/2026 : Binance Spot 48,42 $ ; Capital.com 0,00 $.

---

## 10. Fréquence réelle des signaux et résultat des six règles (mesure du 22 décembre 2026)

Mesure faite pour l'étape 3 de la mission « sécurité du réel ». Script :
`donnees_5_ans/scripts/frequence_signaux.py` (hors dépôt, comme les autres scripts de test).
Méthode : les six règles réellement en service, rejouées avec exactement les fonctions du robot
(`tradebot.backtest`) sur 62 mois de bougies d'1 h (novembre 2021 à décembre 2026), frais, écart,
glissement et financement compris, 100 $ de départ par marché, une position à la fois par marché.
Les plafonds globaux du moteur (4 positions, 2 forex, risque de groupe crypto) ne sont **pas**
rejoués : le vrai nombre d'entrées est inférieur ou égal à celui-ci.

| Marché | Règle | Entrées par mois | Mois sans entrée | Plus d'entrées en un mois | Gagnants | R moyen | Facteur de profit | Net sur 100 $ en 5 ans | Frais payés |
|---|---|---|---|---|---|---|---|---|---|
| BTCUSDT | cassure 1 h | 12,2 | 1 sur 62 | 19 | 33 % | −0,18 | 0,71 | −38,9 $ | 29,7 $ |
| ETHUSDT | tendance (EMA) | 2,3 | 7 sur 62 | 7 | 44 % | −0,02 | 0,89 | −4,6 $ | 7,0 $ |
| SOLUSDT | retour à la moyenne | 2,7 | 4 sur 62 | 7 | 42 % | −0,18 | 0,74 | −13,0 $ | 7,5 $ |
| EURUSD | retour à la moyenne | 4,9 | 3 sur 62 | 10 | 45 % | −0,11 | 0,82 | −26,7 $ | 7,9 $ |
| GBPUSD | tendance (EMA) | 3,0 | 1 sur 62 | 7 | 43 % | −0,04 | 0,93 | −7,7 $ | 7,6 $ |
| GOLD | cassure 1 h | 18,5 | 1 sur 62 | 27 | 40 % | 0,00 | 0,98 | −9,7 $ | 16,6 $ |
| **Total** | | **43,5** | | | | | | **−100,6 $** | 76,3 $ |

Lecture :
- **Aucune des six règles n'est rentable** (facteur de profit inférieur à 1 partout). Au total, six
  comptes de 100 $ perdraient environ 100 $ en 5 ans, soit **environ −20 $ par an sur 600 $**.
- **Les règles qui trade le plus sont celles qui perdent le plus en frais** : BTC (742 entrées,
  29,7 $ de frais) et GOLD (1 125 entrées, 16,6 $ de frais).
- Le robot ne reste jamais longtemps sans occasion : pour chaque marché, presque tous les mois
  contiennent au moins une entrée. Je m'étais donc trompé en parlant d'« un signal tous les 2 à 3 jours ».
- Écart avec le test du 19/12 (ETH 0,95 et GBPUSD 0,96 alors, 0,89 et 0,93 ici) : ce test relançait le
  compte à chaque année, celui-ci rejoue les 5 ans d'un seul tenant. La conclusion est la même.
- Ce n'est pas une prévision : c'est ce que ces règles auraient fait sur le passé.

### Les essais à blanc qui tournent (constat du 22/12/2026, lecture seule)

| Essai | Où | État | Compte pour les critères gelés ? |
|---|---|---|---|
| Suivi de la cassure en 1 jour sur 16 cryptos (`python -m research.experiments.suivi`) | PC, à la demande | pas un programme permanent : il télécharge les prix et calcule | **Oui** : c'est lui qui mesure les 400 trades |
| `essai-blanc` (BTC, ETH, SOL, cassure 1 jour, une vérification par minute) | VPS, conteneur | en marche, 0 trade au 21/12 | Non (essai mécanique, section 6 des critères) |
| `research.essai` (même programme) | PC, tâche « EssaiBlanc-Fidele » | en marche | Non : doublon du conteneur du VPS |
| `tout_seconde.py` (6 marchés à la seconde, modèle ETH, cassures) | PC, tâche « EssaiBlanc-Seconde » | en marche, relancé 16 fois en 24 h, présent à 33 % des contrôles | Non : « curiosité, hors verdict » (bilan du 21/12) |
| `/opt/essai-blanc` et `.ancien` | VPS, dossiers | inutilisés | Non |

Point à trancher (contradiction dans les documents) : le bilan quotidien appelle l'essai du VPS
« le seul qui compte », alors que `docs/CRITERES_ESSAI_A_BLANC.md` (section 6) dit qu'il ne prouve rien
sur la rentabilité et que seul le suivi décrit en section 1 compte pour le succès.
