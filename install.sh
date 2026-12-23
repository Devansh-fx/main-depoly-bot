#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID == 0 ]] || { echo 'Run sudo bash install.sh'; exit 1; }
echo '1) Install / configure  2) Restart  3) Logs  4) Stop  0) Exit'
read -rp 'Option: ' opt
case "$opt" in
1) ;;
2) systemctl restart vps-provision; exit;;
3) journalctl -u vps-provision -f; exit;;
4) systemctl stop vps-provision; exit;;
0) exit;;
*) exit 1;; esac
[[ $(ps -p 1 -o comm=) == systemd ]] || { echo 'Requires a real Linux host with systemd and Incus kernel support; Codespaces unsupported.'; exit 1; }
apt-get update; apt-get install -y incus python3-venv
incus info >/dev/null
if ! incus storage list --format csv | grep -q .; then echo 'Initialize Incus with a quota-capable storage pool (ZFS or Btrfs) and bridge first: incus admin init'; exit 1; fi
read -rsp 'Discord bot token: ' BOT_TOKEN; echo
read -rp 'Discord owner ID: ' OWNER_ID
read -rp 'Public SSH hostname or IPv4: ' SSH_HOST
read -rp 'Total allocatable RAM (MiB): ' MAX_RAM_MB
read -rp 'Total allocatable CPU cores: ' MAX_CPU
read -rp 'Total allocatable disk (GiB): ' MAX_DISK_GB
[[ $BOT_TOKEN =~ ^[A-Za-z0-9._-]+$ && $SSH_HOST =~ ^[A-Za-z0-9.-]+$ && $OWNER_ID =~ ^[0-9]+$ && $MAX_RAM_MB =~ ^[0-9]+$ && $MAX_CPU =~ ^[0-9]+$ && $MAX_DISK_GB =~ ^[0-9]+$ ]] || { echo 'Invalid input'; exit 1; }
install -d -m 700 /opt/vps-provision /var/lib/vps-provision
install -m 600 bot.py requirements.txt /opt/vps-provision/
python3 -m venv /opt/vps-provision/venv
/opt/vps-provision/venv/bin/pip install -r requirements.txt
umask 077
printf 'BOT_TOKEN=%s\nOWNER_ID=%s\nSSH_HOST=%s\nMAX_RAM_MB=%s\nMAX_CPU=%s\nMAX_DISK_GB=%s\nSTATE_DIR=/var/lib/vps-provision\n' "$BOT_TOKEN" "$OWNER_ID" "$SSH_HOST" "$MAX_RAM_MB" "$MAX_CPU" "$MAX_DISK_GB" > /etc/vps-provision.env
cat > /etc/systemd/system/vps-provision.service <<'EOF'
[Unit]
After=network-online.target incus.service
Wants=network-online.target
[Service]
EnvironmentFile=/etc/vps-provision.env
ExecStart=/opt/vps-provision/venv/bin/python -u /opt/vps-provision/bot.py
Restart=on-failure
UMask=0077
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload; systemctl enable --now vps-provision
systemctl status vps-provision --no-pager
