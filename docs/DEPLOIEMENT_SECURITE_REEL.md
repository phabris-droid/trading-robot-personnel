# Mise en ligne de « sécurité du réel » (branche `securite-reel-2026-12`)

Préparé le 22 décembre 2026. **Rien de ceci n'a été exécuté** : ni commit, ni push, ni commande sur le VPS.

> **Mise à jour du 22/12 (décision du propriétaire)** : `config.yaml` met `socle_requis: false` et
> `require_admissible: false` ; le robot ouvre donc des positions en réel. Verrou conservé : perte totale
> de 10 $ depuis le 22/12/2026, puis plus d'entrée. Les contrôles « bloquées par : socle » ci-dessous valent
> seulement si `socle_requis` est remis à `true`. Contrôle à faire à la place : `/statut` doit dire
> « Entrées réelles : AUTORISÉES sans socle … limite de perte totale 10 $ ».

## Ce qui change en ligne
- Le robot n'ouvre plus **aucune nouvelle position en réel** tant que le fichier « socle »
  (`/opt/tradebot/socle/socle_reel.yaml`) n'est pas rempli ET autorisé par le propriétaire.
  Verrou sur tous les chemins : signal, bouton autonome, proposition validée, `/ouvrir`,
  « Ouverture forcée » du tableau de bord.
- Limite de perte totale en réel (10 $ par défaut) : au-delà, plus d'entrée.
- `/tout_arreter` (Telegram) : coupe toute nouvelle entrée ; `/reprendre` la rétablit.
- `/statut`, tableau de bord et `/health` disent si les entrées réelles sont bloquées, et par quoi.
- Les positions déjà ouvertes restent gérées (stops, sorties) : les verrous ne bloquent que les entrées.
- Aucune stratégie, aucun indicateur, aucun réglage de signal n'est modifié.

Un fichier socle absent ou vide **bloque** (le défaut est sûr). L'ancienne version en ligne (92f62b6)
n'a pas ce verrou : elle n'est bloquée que par `require_admissible`.

## Vérifications faites avant mise en ligne (sur le PC)
718 tests réussis (2 `xfail` anciens), ruff et mypy propres, tous les fichiers de test listés dans la CI.

## Ordre des opérations

### A. Sur le VPS, AVANT la mise en ligne (propriétaire)
Le pipeline n'envoie jamais `docker-compose.prod.yml` : c'est vous qui le posez.
1. Copier le nouveau fichier depuis le PC (il ajoute le volume du socle en lecture seule) :
   `scp docker-compose.prod.yml <utilisateur>@213.156.135.38:/opt/tradebot/docker-compose.prod.yml.nouveau`
2. Sur le VPS : garder l'ancien, poser le nouveau, créer le dossier du socle **vide** :
   ```
   cd /opt/tradebot
   cp docker-compose.prod.yml docker-compose.prod.yml.avant-socle
   mv docker-compose.prod.yml.nouveau docker-compose.prod.yml
   sudo install -d -m 755 -o root -g root /opt/tradebot/socle
   ls -la /opt/tradebot/socle        # doit être vide : c'est voulu (= entrées réelles bloquées)
   ```
   Ne pas copier `socle_reel.exemple.yaml` : le robot est bloqué tant qu'aucun fichier n'existe.

### B. Sur le PC (propriétaire, ou moi sur votre accord explicite)
1. Valider les changements, puis commit sur `securite-reel-2026-12`.
2. PR vers `dev`, CI verte, puis `dev` vers `prod`. Le push sur `prod` déclenche CI → image → VPS.
3. Si l'environnement `production` exige une approbation manuelle, approuver dans GitHub.
Aucun push sans votre accord.

### C. Après le déploiement (propriétaire, depuis Telegram et le tableau de bord)
1. `/statut` doit afficher : **« ENTRÉES RÉELLES BLOQUÉES par : socle … »** (et l'admissibilité).
   Si le message dit « autorisées par le socle » : STOP, `/tout_arreter` et prévenir.
2. Tableau de bord : section « verrous » rouge ; `/health` : `entrees_reelles: bloquées`.
3. `/tout_arreter` : la réponse confirme la coupure ; `/statut` montre « commande /tout_arreter ».
   Puis `/reprendre` : le verrou « socle » doit rester (seul le verrou manuel disparaît).
4. Positions : `/statut` donne le même nombre de positions qu'avant (0 aujourd'hui) et le solde Binance
   reste ≈ 48,42 $. Rien n'a été ouvert ni fermé par le déploiement.
5. Sur le VPS : `docker ps` (conteneur `tradebot` healthy), `docker logs --tail 40 tradebot`
   (aucune ligne « ERREUR » ; la ligne de démarrage dit MODE RÉEL).
6. Bouton « Ouverture forcée » d'une paire : doit répondre par un refus.

### D. Retour arrière
- Automatique si `/health` ne répond pas (script `deploy_remote.sh`).
- Manuel : remettre `docker-compose.prod.yml.avant-socle` en place et relancer l'image 92f62b6.
  Attention : la version 92f62b6 n'a PAS le verrou du socle ; avant de revenir en arrière,
  passer le robot en démo ou en pause (`/tout_arreter` n'existe pas dans cette version : utiliser ⏸ Pause).

## Débloquer le réel un jour (pas maintenant)
Seulement quand l'essai à blanc aux critères gelés atteint les seuils de
`docs/CRITERES_ESSAI_A_BLANC.md` : copier `deploy/socle_reel.exemple.yaml`, saisir les résultats
mesurés, écrire l'autorisation et la date, sur le VPS en `root`. Le robot lit le fichier, ne peut pas l'écrire.
Aujourd'hui, aucune des six règles ne remplit ces seuils : **ne pas le faire**.

## Risques restants (hors code)
- Clés Binance et jeton Telegram vus dans des captures : à révoquer et remplacer.
- Accès SSH par mot de passe sur le VPS partagé : à durcir par une règle ciblée (pas `harden_vps.sh` tel quel).
- Argent disparu du Spot : historique Binance à consulter.
- Le verrou n'améliore pas la rentabilité : les six règles perdent sur 5 ans (rapport §10).
