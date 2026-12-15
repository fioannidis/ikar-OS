#!/usr/bin/env bash
# IKAROS Installer - Made by Ikaros (I) and Antigravity AI
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo ./install.sh"
  exit 1
fi

echo "[*] Installing IKAROS dependencies..."
apt-get update -qq
apt-get install -y -qq python3 python3-pip python3-scapy tcpdump nmap aircrack-ng \
  arp-scan avahi-utils samba-common-bin bluez tmux openssl usbmuxd

install -m 755 ikaros.py /usr/local/bin/ikaros

REAL_USER="${SUDO_USER:-root}"
REAL_HOME="$(eval echo "~${REAL_USER}")"

cat << EOF > /etc/systemd/system/ikaros-ui.service
[Unit]
Description=IKAROS Web Console (Flipper One UI)
After=network.target

[Service]
Type=simple
User=root
Environment=HOME=${REAL_HOME}
ExecStart=/usr/bin/python3 /usr/local/bin/ikaros --ui --port 8080
OOMScoreAdjust=-900
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now ikaros-ui.service

echo ""
echo "[+] Installed /usr/local/bin/ikaros and started ikaros-ui.service (port 8080 HTTPS)."
echo "[+] Check initial web login password with: journalctl -u ikaros-ui.service -n 20"
echo "[+] Launch TUI with: sudo ikaros"
