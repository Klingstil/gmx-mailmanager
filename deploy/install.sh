#!/bin/bash
# Installiert den Mailmanager auf einem frischen Ubuntu 24.04 (als root). Mehrfach ausführbar.
# Umgebung: SETUP_CODE (Pflicht), DOMAIN (optional), SRC (Quellverzeichnis)
set -euo pipefail
: "${SETUP_CODE:?}" "${SRC:?}"
if [ ${#SETUP_CODE} -lt 12 ] || [ "$SETUP_CODE" = "EIGENER-LANGER-CODE" ]; then
  echo "SETUP_CODE bitte durch einen eigenen Code mit mindestens 12 Zeichen ersetzen"; exit 1
fi
[[ "$SETUP_CODE" =~ ^[A-Za-z0-9-]+$ ]] || { echo "SETUP_CODE: nur Buchstaben, Ziffern und Bindestrich"; exit 1; }
APP=/opt/mailmanager
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq python3-venv caddy ufw curl unattended-upgrades

if [ -z "${DOMAIN:-}" ]; then      # kostenlose Adresse aus der Server-IP, z. B. 203-0-113-5.sslip.io
  IP=$(ip -4 route get 1.1.1.1 | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  if python3 -c "import ipaddress,sys; sys.exit(ipaddress.ip_address('$IP').is_global)"; then
    IP=$(curl -4fsS --retry 5 https://api.ipify.org)      # Server hinter NAT
  fi
  DOMAIN="${IP//./-}.sslip.io"
fi

id mailmanager >/dev/null 2>&1 || useradd --system --home-dir /var/lib/mailmanager --shell /usr/sbin/nologin mailmanager
install -d -m 755 "$APP"
rm -rf "$APP/mailmanager"
cp -r "$SRC/mailmanager" "$SRC/requirements.txt" "$APP/"
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --disable-pip-version-check -r "$APP/requirements.txt"

install -d -m 700 /etc/mailmanager
[ -s /etc/mailmanager/key ] || (umask 077; openssl rand -hex 32 > /etc/mailmanager/key)
(umask 077; printf 'MAILMANAGER_PUBLIC_HOST=%s\nMAILMANAGER_SETUP_CODE=%s\n' "$DOMAIN" "$SETUP_CODE" > /etc/mailmanager/env)

cat > /etc/systemd/system/mailmanager.service <<'U'
[Unit]
Description=KI-Mailmanager
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
User=mailmanager
WorkingDirectory=/opt/mailmanager
EnvironmentFile=/etc/mailmanager/env
Environment=MAILMANAGER_HOME=/var/lib/mailmanager PYTHONUNBUFFERED=1
LoadCredential=key:/etc/mailmanager/key
StateDirectory=mailmanager
StateDirectoryMode=0700
ExecStart=/opt/mailmanager/venv/bin/python -m mailmanager
Restart=always
RestartSec=10
MemoryMax=600M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
CapabilityBoundingSet=
[Install]
WantedBy=multi-user.target
U
# Wächter: startet den Dienst neu, falls er zwar läuft, aber nicht mehr arbeitet
cat > /etc/systemd/system/mailmanager-wache.service <<'U'
[Unit]
Description=Mailmanager prüfen
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'curl -fsS -m 20 --retry 2 --retry-all-errors http://127.0.0.1:8765/health >/dev/null || systemctl restart mailmanager'
U
cat > /etc/systemd/system/mailmanager-wache.timer <<'U'
[Unit]
Description=Mailmanager alle 5 Minuten prüfen
[Timer]
OnBootSec=5min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
U
cat > /etc/caddy/Caddyfile <<C
$DOMAIN {
	encode gzip
	header Strict-Transport-Security "max-age=31536000"
	reverse_proxy 127.0.0.1:8765
}
C
ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
systemctl daemon-reload
systemctl enable mailmanager mailmanager-wache.timer caddy
systemctl restart mailmanager mailmanager-wache.timer caddy
echo "Fertig: https://$DOMAIN"
