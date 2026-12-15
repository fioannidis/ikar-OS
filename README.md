# IKAROS

**Made by Ikaros (I) and Antigravity AI**

**IKAROS** is a Flipper One-inspired Linux security, RF/IR, and network diagnostics toolkit with both an interactive **SSH/Terminal TUI** (`sudo ikaros`) and a mobile-first **HTTPS Web Console** (`--ui`).

Designed for Raspberry Pi (OS / Kali / Debian / Ubuntu) and Linux laptops.

> **Legal Notice:** Use IKAROS only on networks, hardware, and devices you own or have explicit written authorization to test.

---

## Features

- **Flipper One-Style HTTPS Web Console (`:8080`)**
  - Self-signed TLS (`web_cert.pem` / `web_key.pem`), `scrypt`-hashed credentials, rate limiting (5 failures → 30s lockout), `Secure; HttpOnly; SameSite=Strict` session cookies.
  - Auto-generates a one-time random password on first launch (or set `IKAROS_WEB_USER` / `IKAROS_WEB_PASS`, or change anytime in TUI **Setup → Set Web Login Password**).
  - Live hardware LEDs (`ETH0`, `ETH1`, `WI-FI`, `LINK`, `TOR`) and CPU/Temp/RAM telemetry.
- **Wi-Fi Device Finder & Real-Time dBm Signal Radar**
  - 10s scan (`airodump-ng` on monitor-capable adapters) showing APs, **Clients → APs** associations, OUI vendor lookup, and `[CAM/IoT?]` flagging.
  - **Real-time dBm Radar (`DbmTracker`):** Kernel-filtered `tcpdump` RadioTap stream, median-of-3 + EMA smoothing, Free-Space Path Loss distance estimate, and 40-point rolling sparkline at `250ms` refresh.
- **Ethernet Sniffer & Stealth Inline Bridge Tap**
  - Single-port `tcpdump` capture + **2-port transparent inline bridge (`ikaros-br0`)** with IPv4/IPv6 flushed (`disable_ipv6=1`), STP off, and `group_fwd_mask 65528`.
  - Live protocol breakdown (`TCP`, `UDP`, `TLS`, `DNS`, `ARP`, `ICMP`), top talkers, ARP MAC-change alerts, and RAM-backed `/dev/shm` `.pcap` buffers flushed to `loot/eth/` on stop.
  - Scapy live packet feed & passive ARP watch (`--ethsniff live|arp <iface>`).
- **Flipper One Nmap LCD & Multi-Source Name Resolution**
  - Two-phase Nmap scanner (`-sn` discovery → port/service scan) with auto-detected device icons (`phone`, `cam`, `laptop`, `desktop`, `router`, `iot`), DHCP/PTR/mDNS/NetBIOS name resolution, and `.txt` report saving.
- **Infrared Studio & Massive Flipper-IRDB Support**
  - Supports **ELKSMART USB IR (`045c:0195`)** and **LIRC** (`/dev/lirc*`).
  - Record, decode, replay, export/import **Flipper Zero `.ir`** files (`type: raw` & `type: parsed`), browse **Flipper `.sub`** files, run **IR Universal Sweep (QE)** with persistent custom categories (`~/.ikaros/ir_qe_config.json`), **Find Power On/Off (All Remotes)**, and browse an optional local **Flipper-IRDB** (`~/.ikaros/irdb`).
- **iPhone GPS Simulator (`vanish` / `pymobiledevice3`)**
  - Lock an unlocked, trusted USB-connected iPhone (with Developer Mode ON) to presets, coordinates, or OpenStreetMap place names (auto-manages `tunneld` for iOS 17+).
- **Bluetooth Scanner, Terminal / `.py` Runner, File Upload & Panic Wipe**
  - BLE/Classic scanner with OUI vendor fallback, web file upload (`~/uploads/`), 2nd-terminal `tmux` runner (`ikaros-split:0.1`), and **Panic / Loot Wipe** (`--panic-wipe [--halt]`).

---

## Quick Install (Raspberry Pi OS / Kali / Debian / Ubuntu)

```bash
git clone https://github.com/YOUR_USERNAME/ikaros.git
cd ikaros
chmod +x install.sh
sudo ./install.sh
```

Run the TUI:
```bash
sudo ikaros
```

Or run the HTTPS Web Console manually:
```bash
sudo python3 /usr/local/bin/ikaros --ui --port 8080
```

*(Optional)* Clone the community Flipper Zero IR database for 8,900+ remotes:
```bash
git clone --depth 1 https://github.com/Lucaslhm/Flipper-IRDB.git ~/.ikaros/irdb
```

---

## Configuration (Environment Variables)

| Variable | Description | Default |
| --- | --- | --- |
| `IKAROS_HOME` | Data/profile directory | `~/.ikaros` |
| `IKAROS_WEB_USER` | Initial Web Console username | `admin` |
| `IKAROS_WEB_PASS` | Initial Web Console password | Random generated on first run |

---

## License

[MIT](LICENSE)
