"""Étape 10 (CDC §8) : garde-fous des scripts de déploiement, vérifiés SANS les exécuter
(CLAUDE.md : jamais d'exécution de deploy/*.sh sans demande explicite). La syntaxe et
shellcheck sont vérifiés par la CI (point « Scripts shell »)."""
import re
from pathlib import Path

import yaml

DEPLOY = Path(__file__).parents[1] / "deploy"
ROOT = Path(__file__).parents[1]


def _read(name):
    return (DEPLOY / name).read_text(encoding="utf-8")


def test_scripts_are_strict_bash():
    for name in ("harden_vps.sh", "install_systemd.sh", "deploy_remote.sh"):
        text = _read(name)
        assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text, name
    assert _read("audit_vps.sh").startswith("#!/usr/bin/env bash")


def test_harden_ssh_key_only_with_automatic_rollback_after_10_minutes():
    text = _read("harden_vps.sh")
    for line in ("PasswordAuthentication no", "PermitRootLogin no", "PubkeyAuthentication yes"):
        assert line in text
    assert "--on-active=10min" in text and "--confirm-ssh" in text
    assert "sshd -t" in text                              # config invalide -> annulée
    assert "aucune clé SSH" in text                       # refuse de s'enfermer dehors


def test_harden_firewall_fail2ban_updates_clock_and_backup():
    text = _read("harden_vps.sh")
    assert "ufw default deny incoming" in text and "ufw allow OpenSSH" in text
    assert re.search(r'if \[ "\$HTTPS" -eq 1 \]; then\n\s+ufw allow 80/tcp', text)
    assert "fail2ban" in text and 'Automatic-Reboot-Time "04:00"' in text
    assert "chrony" in text
    assert "tradebot-data" in text and "--symmetric" in text and "-mtime +14" in text


def test_audit_is_read_only():
    text = _read("audit_vps.sh")
    forbidden = ["apt-get install", "rm -", "systemctl stop", "systemctl restart",
                 "ufw allow", "chmod ", "docker compose", "> /etc"]
    assert not [w for w in forbidden if w in text]
    for check in ("passwordauthentication no", "permitrootlogin no", "ufw", "fail2ban",
                  "NTPSynchronized", "10001", "ReadonlyRootfs", "127.0.0.1", "600",
                  "-mtime -1"):
        assert check in text, check


def test_systemd_fallback_refuses_two_robots_and_is_hardened():
    text = _read("install_systemd.sh")
    assert "docker ps" in text and "deux robots" in text
    assert "requirements.lock" in text and ".env doit être en 600" in text
    unit = _read("tradebot.service")
    for directive in ("User=trader", "NoNewPrivileges=true", "ProtectSystem=strict",
                      "ReadWritePaths=/opt/tradebot/data", "KillSignal=SIGTERM",
                      "TimeoutStopSec=90", "Environment=DASHBOARD_HOST=127.0.0.1"):
        assert directive in unit, directive


def test_containers_hardening_matches_cdc():
    """Dockerfile et docker-compose (CDC §8) : uid 10001, lecture seule, contrôle de santé,
    port publié sur 127.0.0.1 seulement — local ET production."""
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001" in dockerfile and "HEALTHCHECK" in dockerfile
    for name in ("docker-compose.yml", "docker-compose.prod.yml"):
        svc = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))["services"]["tradebot"]
        assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in svc["security_opt"], name
        assert all(p.startswith("127.0.0.1:") for p in svc["ports"]), name
        assert svc["stop_grace_period"] == "90s", name


def test_backup_and_audit_cover_both_docker_and_systemd_modes():
    """K4 : la sauvegarde et l'audit fonctionnent aussi en mode de repli systemd."""
    harden = _read("harden_vps.sh")
    assert "docker volume inspect tradebot-data" in harden
    assert "/opt/tradebot/data" in harden and "--network none" in harden
    audit = _read("audit_vps.sh")
    assert "systemctl is-active --quiet tradebot" in audit and "mode de repli" in audit


def test_ssh_dropin_is_read_before_cloud_init():
    """Sécurité n° 5 : sshd retient la première valeur lue ; le fichier du robot doit passer
    avant 50-cloud-init.conf (ordre alphabétique), l'ancien 99- est supprimé."""
    text = _read("harden_vps.sh")
    assert 'SSHD_DROPIN="/etc/ssh/sshd_config.d/00-tradebot.conf"' in text
    assert 'rm -f "$SSHD_DROPIN_OLD"' in text


def test_tool_and_base_images_are_pinned_and_trivy_never_gets_the_docker_socket():
    """Audit sécurité n° 3 et 11 : images figées par empreinte, Trivy sans socket Docker,
    publication réservée à la branche prod (n° 12)."""
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    cd = (ROOT / ".github" / "workflows" / "cd-prod.yml").read_text(encoding="utf-8")
    for name in ("GITLEAKS_IMAGE", "ACTIONLINT_IMAGE", "TRIVY_IMAGE"):
        assert re.search(rf"{name}: \S+@sha256:[0-9a-f]{{64}}", ci), name
    assert "docker.sock" not in ci and "docker.sock" not in cd
    assert "if: github.ref == 'refs/heads/prod'" in cd
    assert re.search(r"^FROM python:\S+@sha256:[0-9a-f]{64}", (ROOT / "Dockerfile").read_text(
        encoding="utf-8"), re.M)
    assert re.search(r"alpine:\S+@sha256:[0-9a-f]{64}", _read("harden_vps.sh"))
    assert (ROOT / ".github" / "dependabot.yml").exists()


def test_every_github_action_is_pinned_by_commit_sha():
    """Audit sécurité n° 4 : une étiquette (v4) peut être déplacée ; un SHA complet non."""
    files = list((ROOT / ".github").rglob("*.yml"))
    uses = [line.strip() for f in files for line in f.read_text(encoding="utf-8").splitlines()
            if re.match(r"\s*(-\s*)?uses:\s*[a-z]", line)]
    assert uses
    assert all(re.search(r"@[0-9a-f]{40}\b", u) for u in uses), \
        [u for u in uses if not re.search(r"@[0-9a-f]{40}\b", u)]


def test_external_surveillance_is_read_only_secretless_and_documented():
    """27 déc. 2026 : surveillance externe de /health depuis GitHub. Lecture seule d'une page
    publique : aucun secret, aucune permission, aucune action tierce, HTTPS exigé, URL en variable
    (jamais écrite dans le dépôt)."""
    wf = (ROOT / ".github" / "workflows" / "surveillance.yml").read_text(encoding="utf-8")
    assert 'cron: "*/15 * * * *"' in wf and "permissions: {}" in wf
    assert "secrets." not in wf and "uses:" not in wf
    assert "vars.SURVEILLANCE_URL" in wf and "https://*)" in wf
    assert "exit 1" in wf and "200|401)" in wf
    # /health est caché d'Internet (nginx, règle S13) : jamais interrogé depuis l'extérieur
    assert '"$URL/health"' not in wf
    assert not re.search(r"https://[a-z0-9.-]+\.[a-z]{2,}", wf.replace("https://*)", ""))  # aucune adresse en dur
    guide = (ROOT / "docs" / "EXPLOITATION.md").read_text(encoding="utf-8")
    assert "SURVEILLANCE_URL" in guide and "Revenir à la version précédente" in guide


def test_deploy_key_is_limited_to_a_forced_command_accepting_only_a_digest():
    """Audit sécurité n° 5 (décision : commande forcée) : la clé du pipeline n'ouvre aucun
    shell, l'utilisateur deploy n'a ni Docker ni .env, l'image est exigée par empreinte."""
    harden = _read("harden_vps.sh")
    assert 'restrict,command="/usr/local/sbin/tradebot-deploy"' in harden
    assert "--shell /usr/sbin/nologin" in harden and "visudo -cf" in harden
    # régression du 8 déc. 2026 : avec nologin comme shell, sshd ne pouvait pas lancer la
    # commande forcée ; le shell du compte est la commande forcée elle-même (posé APRÈS
    # l'écriture du script, à chaque passage)
    shell_set = harden.index('usermod -s /usr/local/sbin/tradebot-deploy "$DEPLOY_USER"')
    assert shell_set > harden.index("cat > /usr/local/sbin/tradebot-deploy <<'EOF'")
    assert "NOPASSWD: /usr/local/sbin/tradebot-deploy-run" in harden
    # seule l'image de CE dépôt (audit sécurité n° 5 du 18 novembre)
    assert r"^ghcr\.io/phabris-droid/trading-robot-personnel@sha256:[0-9a-f]{64}$" in harden
    assert 'usermod -aG docker "$DEPLOY_USER"' not in harden
    # régression du 9 déc. 2026 : le vrai GITHUB_TOKEN était refusé (format plus long, « . »
    # et « - ») ; aucun caractère de shell n'est accepté pour autant
    regle = re.search(r'\[\[ "\$GHCR_TOKEN" =~ \^\[([^\]]+)\]\{20,(\d+)\}\$ \]\]', harden)
    assert regle and regle.group(1) == "A-Za-z0-9_.-" and int(regle.group(2)) >= 2048
    # fullmatch : comme l'ERE de bash (en Python, « $ » accepterait un \n final)
    autorise = re.compile(rf"[{regle.group(1)}]{{20,{regle.group(2)}}}")
    assert autorise.fullmatch("ghs_" + "a" * 36) and autorise.fullmatch("ghs_" + "Ab.c-d_9" * 60)
    for mauvais in ("ghs_" + "a" * 30 + c for c in (" ", ";", "$", "`", "'", "\n", "/")):
        assert not autorise.fullmatch(mauvais), repr(mauvais)
    cd = (ROOT / ".github" / "workflows" / "cd-prod.yml").read_text(encoding="utf-8")
    assert '"$U@$H" deploy' in cd and "scp " not in cd and "bash -s" not in cd


def test_pasted_vps_secrets_are_normalised_and_the_host_key_still_checked():
    """Régression du 9 déc. 2026 : « No ED25519 host key is known for *** ». Les secrets
    collés à la main (retours Windows, espaces, ligne coupée, IP absente) sont remis en
    forme ; la CLÉ du serveur reste vérifiée (StrictHostKeyChecking=yes + comparaison
    d'empreinte) et une erreur explicite remplace l'arrêt muet sous bash -eo pipefail."""
    cd = (ROOT / ".github" / "workflows" / "cd-prod.yml").read_text(encoding="utf-8")
    assert "tr -s '[:space:]' ' '" in cd and "ssh-*|ecdsa-*)" in cd
    assert cd.count("tr -d '[:space:]')") == 3                # VPS_HOST (2 étapes), VPS_USER
    assert """printf '%s\\n' "$K" | tr -d '\\r' > ~/.ssh/id_deploy""" in cd
    assert "StrictHostKeyChecking=yes" in cd and "StrictHostKeyChecking=no" not in cd
    assert "ssh-keyscan -T 10 -t ed25519" in cd and '[ "$recue" != "$attendue" ]' in cd
    assert cd.count("head -1 || true)") == 2
    assert "::error::VPS_KNOWN_HOSTS illisible" in cd and "::error::VPS_SSH_KEY illisible" in cd


def test_backups_use_the_owner_public_key_and_an_off_site_copy():
    """Audit sécurité n° 6 (décision : clé publique + copie externe)."""
    harden = _read("harden_vps.sh")
    assert "--backup-key" in harden and "--backup-remote" in harden
    assert "--recipient-file" in harden and "--encrypt" in harden
    assert "rclone copy" in harden and "logger -p user.err" in harden
    audit = _read("audit_vps.sh")
    assert "clé publique du propriétaire" in audit and "copie externe" in audit


def test_caddy_forces_https_and_hides_health():
    """Audit sécurité n° 13 : HSTS, /health non exposé sur Internet."""
    caddy = _read("Caddyfile")
    assert "Strict-Transport-Security" in caddy and "respond /health 404" in caddy
    assert "reverse_proxy 127.0.0.1:8080" in caddy


def test_shared_server_mode_leaves_ssh_firewall_clock_and_reboots_untouched():
    """Décision du 8 déc. 2026 : le VPS héberge d'autres sites administrés en root. Avec
    --serveur-partage, « AllowUsers trader deploy » couperait leur accès : SSH, pare-feu,
    fuseau horaire et redémarrage automatique ne sont pas touchés ; le reste s'applique."""
    harden = _read("harden_vps.sh")
    assert "--serveur-partage) SHARED=1" in harden
    blocks = re.findall(r'if \[ "\$SHARED" -eq 1 \]; then\n(.*?)\n(?:else|elif)', harden, re.S)
    assert len(blocks) == 3
    for block in blocks:   # chaque branche « serveur partagé » ne fait qu'écrire un message
        assert all(line.strip().startswith(("log ", "#")) for line in block.splitlines())
    shared_ssh, normal_ssh = harden.split('elif rm -f "$SSHD_DROPIN_OLD"')
    # la config SSH (AllowUsers trader deploy) n'est écrite que hors serveur partagé
    assert "systemctl reload ssh" not in shared_ssh.split('if [ "$SHARED" -eq 1 ]')[-1]
    assert """printf '%s\\n' "$desired" > "$SSHD_DROPIN.new\"""" in normal_ssh
    shared_else = harden.split("serveur partagé : ni redémarrage")[1].split("\nfi\n")[0]
    assert "timedatectl set-timezone UTC" in shared_else and "Automatic-Reboot" in shared_else
    # appliqués dans tous les cas (hors de tout bloc conditionnel : en début de ligne)
    for always in ("systemctl enable --now fail2ban", "systemctl enable --now chrony",
                   "systemctl enable --now tradebot-backup.timer",
                   "systemctl enable --now unattended-upgrades"):
        assert re.search(rf"^{re.escape(always)}", harden, re.M), always


def test_nginx_on_the_shared_server_matches_the_caddy_guarantees():
    """Décision du 8 déc. 2026 : sur le VPS partagé, nginx (déjà en place) remplace Caddy.
    Mêmes garanties que deploy/Caddyfile (S13) : HTTPS imposé, /health jamais exposé,
    tableau de bord jamais servi en HTTP, adresse du client REMPLACÉE (le robot lit la
    dernière adresse de X-Forwarded-For pour l'anti-force-brute)."""
    conf = _read("nginx-mon-tradebot.conf")
    http, https = conf.split("listen 443")
    assert "return 301 https://$host$request_uri;" in http and "proxy_pass" not in http
    assert 'Strict-Transport-Security "max-age=31536000" always' in https
    assert re.search(r"location = /health \{\s*return 404;", https)
    assert "proxy_pass http://127.0.0.1:8080;" in https
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in https
    assert "$proxy_add_x_forwarded_for" not in conf and "server_tokens off;" in https


def test_ssh_is_limited_to_the_robot_accounts():
    """Audit sécurité n° 14 : aucun autre compte (ex. « ubuntu ») ne peut se connecter."""
    assert "AllowUsers trader deploy" in _read("harden_vps.sh")
    assert "AllowUsers" in _read("audit_vps.sh")


def test_every_dependency_is_pinned_with_sha256_hashes_and_installed_with_require_hashes():
    """Audit sécurité n° 11 : une version republiée ou modifiée sur PyPI est refusée."""
    for name in ("requirements.lock", "requirements-dev.lock", "requirements-build.lock"):
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
        pins = [i for i, line in enumerate(lines) if re.match(r"^[A-Za-z0-9._-]+==", line)]
        assert pins, name
        for i in pins:
            assert lines[i].endswith(" \\") and lines[i + 1].strip().startswith(
                "--hash=sha256:"), (name, lines[i])
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes" in dockerfile and "--no-build-isolation" in dockerfile
    assert "--require-hashes" in _read("install_systemd.sh")


def test_backup_archives_a_consistent_sqlite_copy():
    """Audit sécurité n° 6 du 18 nov. : jamais une copie de base en cours d'écriture."""
    harden = _read("harden_vps.sh")
    assert "python -m tradebot.snapshot" in harden
    assert "--exclude=./*.db --exclude=./*.db-wal --exclude=./*.db-shm" in harden


def test_audit_checks_the_deploy_account_and_old_backup_passphrase():
    """Audit sécurité n° 15 du 18 nov. : l'audit vérifie la règle sudo, la commande forcée
    de chaque clé du compte deploy et signale l'ancienne phrase de chiffrement."""
    audit = _read("audit_vps.sh")
    assert "/etc/sudoers.d/tradebot-deploy" in audit
    assert 'restrict,command="/usr/local/sbin/tradebot-deploy"' in audit
    assert "/root/.tradebot-backup-pass" in audit
    harden = _read("harden_vps.sh")
    # la règle vérifiée par l'audit est exactement celle posée par harden_vps.sh
    assert "'%s ALL=(%s) NOPASSWD: /usr/local/sbin/tradebot-deploy-run\\n'" in harden
    assert 'DEPLOY_USER="deploy"' in harden and 'APP_USER="trader"' in harden


def test_prod_accepts_only_dev_from_this_repository():
    """Audit sécurité du 30 nov. : une copie du dépôt avec sa propre branche « dev » passait
    la règle (seul le nom était vérifié)."""
    wf = (ROOT / ".github" / "workflows" / "branches.yml").read_text(encoding="utf-8")
    assert "github.event.pull_request.head.repo.full_name" in wf
    assert '[ "$SOURCE_REPO" != "$THIS_REPO" ]' in wf
    assert "pull_request_target" not in wf
