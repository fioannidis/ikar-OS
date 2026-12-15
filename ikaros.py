#!/usr/bin/env python3
"""IKAROS Control v3.0.0 - Flipper One-style terminal & HTTPS web multitool.
Made by Ikaros (I) and Antigravity AI.
Features: IR (ELKSMART USB + LIRC + Flipper .ir/.sub + IRDB + LG CreateBoard),
Wi-Fi (Monitor Mode + Real-Time dBm Radar), Eth Sniffer & Stealth Bridge,
Nmap Flipper LCD, Bluetooth, iPhone GPS, Custom Commands, Profiles & Power."""
import collections, csv, glob, hashlib, hmac, http.cookies, http.server, json, locale, os
import queue, re, secrets, shlex, shutil, signal, socket, subprocess, sys, tempfile
import threading, time, traceback, urllib.parse, urllib.request
try:
    import curses
except ImportError:
    curses = None

VERSION = "3.0.0"

def _real_user_home():
    """Always use the real user's home (even under `sudo ikaros` or `sudo su`) so
    custom commands, saved IR codes, .ir controllers & profiles persist consistently."""
    su = os.environ.get("SUDO_USER")
    if su and su != "root":
        p = os.path.expanduser("~" + su)
        if os.path.isdir(p):
            return p
    if os.environ.get("IKAROS_HOME"):
        return os.path.expanduser(os.environ["IKAROS_HOME"])
    return os.path.expanduser("~")

def _local_ips():
    ips = []
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], capture_output=True, text=True, timeout=2).stdout
        for ln in out.splitlines():
            m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)", ln)
            if m:
                ips.append((m.group(1), int(m.group(2))))
    except Exception:
        pass
    return ips

def _default_subnet():
    import ipaddress
    for ip, pfx in _local_ips():
        try:
            return str(ipaddress.ip_network("%s/%d" % (ip, pfx), strict=False))
        except ValueError:
            pass
    return "192.168.1.0/24"

HOME = os.path.join(_real_user_home(), ".ikaros")
PROFILES = os.path.join(HOME, "profiles")
STATE = os.path.join(HOME, "state.json")
CUSTOM_CMDS_FILE = os.path.join(HOME, "custom_commands.json")
IR_REMOTES_DIR = os.path.join(HOME, "ir_remotes")
SUBDIRS = ("notes", "loot", "logs", "signals")

# Cached binary lookup so menu redraws are instantaneous over SSH
_WHICH_CACHE = {}
def which_cached(exe):
    if exe not in _WHICH_CACHE:
        _WHICH_CACHE[exe] = shutil.which(exe)
    return _WHICH_CACHE[exe]

def clear_caches():
    _WHICH_CACHE.clear()

TOOLS = [
    ("Network", "Ping", "ping -c 4 {t}", "Check host reachability"),
    ("Network", "Traceroute", "traceroute {t}", "Show network route"),
    ("Network", "DNS lookup", "dig {t} +noall +answer", "Query DNS records"),
    ("Network", "Listening ports", "ss -tulpn", "Open ports on this host"),
    ("Network", "Wi-Fi networks", "nmcli dev wifi list", "Nearby access points"),
    ("Network", "HTTP headers", "curl -sIL {t}", "Fetch HTTP response headers"),
    ("Network", "Public IP", "curl -s https://ifconfig.me", "External IP address"),
    ("Network", "Routes", "ip route", "Kernel routing table"),
    ("Network", "Neighbors (ARP)", "ip neigh", "LAN ARP table"),
    ("Recon", "Whois", "whois {t}", "Domain / IP ownership"),
    ("Recon", "Nmap quick", "nmap -T4 -F {t}", "Fast top-port scan"),
    ("Recon", "Nmap services", "nmap -sV -T4 {t}", "Service version detection"),
    ("Recon", "LAN hosts", "nmap -sn {t}", "Live hosts, e.g. 192.168.1.0/24"),
    ("Web", "WhatWeb", "whatweb {t}", "Fingerprint web stack"),
    ("Web", "Nikto", "nikto -h {t}", "Web server scanner"),
    ("Password", "Hash identify", "hash-identifier", "Identify hash format"),
    ("Password", "John benchmark", "john --test=5", "Benchmark John the Ripper"),
    ("Wireless", "Wi-Fi interfaces", "iw dev", "Wireless adapters and modes"),
]

EXTERNAL = [
    {"name": "Metasploit Framework", "cmd": "msfconsole", "argv": ["msfconsole"],
     "desc": "Exploitation framework console", "install": "sudo apt install metasploit-framework"},
    {"name": "TorNet", "cmd": "tornet --interval 5 --count 0", "argv": ["tornet", "--interval", "5", "--count", "0"],
     "desc": "Rotate exit IP over Tor every 5s", "install": "sudo apt install tor && pip install --user tornet"},
    {"name": "Hydra", "cmd": "hydra", "argv": ["hydra"],
     "desc": "Network login brute-forcer", "install": "sudo apt install hydra"},
    {"name": "Aircrack-ng", "cmd": "aircrack-ng", "argv": ["aircrack-ng"],
     "desc": "Wi-Fi handshake cracking suite", "install": "sudo apt install aircrack-ng"},
    {"name": "Wireshark", "cmd": "wireshark", "argv": ["wireshark"],
     "desc": "Graphical packet analyzer", "install": "sudo apt install wireshark"},
]

MODES = [
    ("Desktop", "ikaros-desktop.target", "graphical.target", ""),
    ("Router / AP", "ikaros-router.target", "multi-user.target", "hostapd.service dnsmasq.service"),
    ("Monitor", "ikaros-monitor.target", "multi-user.target", ""),
    ("Headless", "ikaros-headless.target", "multi-user.target", "ssh.service"),
]

NMAP_PRESETS = [
    ("Quick Top Ports",      "-T4 -F",                 "Fast scan of top 100 ports"),
    ("Service & Version",    "-sV -T4",                "Detect service versions"),
    ("LAN Host Discovery",   "-sn",                    "Ping sweep (e.g. 192.168.2.0/24)"),
    ("Aggressive OS/Script", "-A -T4",                 "OS, version, scripts & traceroute"),
    ("Full All 65535 Ports", "-p- -T4",                "Scan every TCP port"),
    ("Vuln Scripts",         "-sV --script vuln -T4",  "Run NSE vulnerability scripts"),
    ("UDP Top 50",           "-sU --top-ports 50",     "Common UDP services (needs sudo)"),
    ("Custom Nmap Flags",    "CUSTOM",                 "Type your own nmap flags"),
]

NAMES = {
    "ip": {"apt": "iproute2"}, "ping": {"apt": "iputils-ping"},
    "dig": {"apt": "bind9-dnsutils"}, "ss": {"apt": "iproute2"},
    "nmcli": {"apt": "network-manager"},
}
PMS = [("apt", "apt-get", ["install", "-y"]), ("dnf", "dnf", ["install", "-y"]),
       ("pacman", "pacman", ["-S", "--noconfirm", "--needed"]), ("apk", "apk", ["add"])]

# Background jobs tracked cleanly (e.g. LG CreateBoard Share)
BG_PROCS = {}


# ---------- Arduino-IRremote Protocol Engine ----------
IR_PROTOCOLS = {
    "NEC":       {"carrier": 38000, "desc": "NEC / Extended NEC (LG, TVs, LEDs, Boards)"},
    "NEC2":      {"carrier": 38000, "desc": "NEC2 (full-frame repeat)"},
    "Apple":     {"carrier": 38000, "desc": "Apple IR (vendor 0x87EE)"},
    "Samsung":   {"carrier": 38000, "desc": "Samsung 32-bit (TVs, signage, soundbars)"},
    "Sony12":    {"carrier": 40000, "desc": "Sony SIRCS 12-bit"},
    "Sony15":    {"carrier": 40000, "desc": "Sony SIRCS 15-bit"},
    "Sony20":    {"carrier": 40000, "desc": "Sony SIRCS 20-bit"},
    "RC5":       {"carrier": 36000, "desc": "Philips RC5 Manchester"},
    "RC6":       {"carrier": 36000, "desc": "Philips RC6 Mode 0"},
    "Panasonic": {"carrier": 37000, "desc": "Panasonic / Kaseikyo 48-bit"},
    "JVC":       {"carrier": 38000, "desc": "JVC 16-bit"},
    "LG":        {"carrier": 38000, "desc": "LG 28-bit"},
    "Denon":     {"carrier": 38000, "desc": "Denon / Sharp 15-bit"},
}

def _match(val, target, tol=0.25):
    v = abs(val)
    return target * (1.0 - tol) <= v <= target * (1.0 + tol)

def _clean_pulses(pulses):
    out = []
    for p in pulses or []:
        try:
            v = int(round(p))
        except (TypeError, ValueError):
            continue
        if v == 0:
            continue
        if not out:
            if v < 0:
                continue
            out.append(v)
        else:
            if (out[-1] > 0) == (v > 0):
                out[-1] += v
            else:
                out.append(v)
    while out and out[-1] < 0:
        out.pop()
    return out

def _encode_pd(bits_val, nbits, hdr_m, hdr_s, bit_m, zero_s, one_s, lsb=True):
    p = [hdr_m, -hdr_s] if hdr_m else []
    rng = range(nbits) if lsb else range(nbits - 1, -1, -1)
    for i in rng:
        p.append(bit_m)
        p.append(-(one_s if ((bits_val >> i) & 1) else zero_s))
    p.append(bit_m)
    return p

def encode_ir_protocol(protocol, address, command, repeats=0):
    proto = str(protocol).strip()
    addr, cmd = int(address), int(command)
    reps = max(0, min(10, int(repeats or 0)))

    if proto in ("NEC", "NECext", "NEC2", "Apple"):
        if proto == "Apple":
            addr = 0x87EE
        a_lo = addr & 0xFF
        a_hi = (addr >> 8) & 0xFF if addr > 0xFF else (~a_lo & 0xFF)
        c_lo, c_hi = cmd & 0xFF, ~cmd & 0xFF
        word = a_lo | (a_hi << 8) | (c_lo << 16) | (c_hi << 24)
        frame = _encode_pd(word, 32, 9000, 4500, 560, 560, 1690, True)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-40000] + (frame if proto == "NEC2" else [9000, -2250, 560]))
        return _clean_pulses(pulses), 38000

    if proto in ("Samsung", "Samsung32"):
        a_lo = addr & 0xFF
        a_hi = (addr >> 8) & 0xFF if addr > 0xFF else a_lo
        c_lo, c_hi = cmd & 0xFF, ~cmd & 0xFF
        word = a_lo | (a_hi << 8) | (c_lo << 16) | (c_hi << 24)
        frame = _encode_pd(word, 32, 4500, 4500, 560, 560, 1690, True)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-46000] + frame)
        return _clean_pulses(pulses), 38000

    if proto in ("Sony12", "Sony15", "Sony20", "Sony", "SIRC", "SIRC15", "SIRC20"):
        bits = 15 if proto in ("Sony15", "SIRC15") else (20 if proto in ("Sony20", "SIRC20") else 12)
        word = (cmd & 0x7F) | ((addr & ((1 << (bits - 7)) - 1)) << 7)
        frame = [2400]
        for i in range(bits):
            frame.extend([-600, 1200 if ((word >> i) & 1) else 600])
        pulses = list(frame)
        for _ in range(max(2, reps)):
            pulses.extend([-25000] + frame)
        return _clean_pulses(pulses), 40000

    if proto in ("RC5", "RC5X"):
        u, s2 = 889, 0 if (cmd & 0x40) else 1
        frame_v = (1 << 13) | (s2 << 12) | ((addr & 0x1F) << 6) | (cmd & 0x3F)
        raw = []
        for i in range(13, -1, -1):
            raw.extend([-u, u] if ((frame_v >> i) & 1) else [u, -u])
        frame = _clean_pulses(raw)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-89000] + frame)
        return _clean_pulses(pulses), 36000

    if proto == "RC6":
        u, raw = 444, [2666, -889]
        for bit in (1, 0, 0, 0):
            raw.extend([u, -u] if bit else [-u, u])
        raw.extend([-2 * u, 2 * u])
        data = ((addr & 0xFF) << 8) | (cmd & 0xFF)
        for i in range(15, -1, -1):
            raw.extend([u, -u] if ((data >> i) & 1) else [-u, u])
        frame = _clean_pulses(raw)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-80000] + frame)
        return _clean_pulses(pulses), 36000

    if proto in ("Panasonic", "Kaseikyo"):
        v_lo, v_hi = 0x02, 0x20
        v_par = ((v_lo ^ v_hi) & 0x0F) ^ (((v_lo ^ v_hi) >> 4) & 0x0F)
        b2 = (v_par & 0x0F) | (((addr >> 8) & 0x0F) << 4)
        b3, b4 = addr & 0xFF, cmd & 0xFF
        b5 = (b2 ^ b3 ^ b4) & 0xFF
        word = v_lo | (v_hi << 8) | (b2 << 16) | (b3 << 24) | (b4 << 32) | (b5 << 40)
        frame = _encode_pd(word, 48, 3500, 1750, 432, 432, 1296, True)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-74000] + frame)
        return _clean_pulses(pulses), 37000

    if proto == "JVC":
        word = (addr & 0xFF) | ((cmd & 0xFF) << 8)
        frame = _encode_pd(word, 16, 8400, 4200, 525, 525, 1575, True)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-25000] + _encode_pd(word, 16, 0, 0, 525, 525, 1575, True))
        return _clean_pulses(pulses), 38000

    if proto == "LG":
        a, c = addr & 0xFF, cmd & 0xFFFF
        chk = ((c >> 12) + (c >> 8) + (c >> 4) + c) & 0x0F
        word = (a << 20) | (c << 4) | chk
        frame = _encode_pd(word, 28, 9000, 4500, 550, 550, 1650, False)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-30000, 9000, -2250, 550])
        return _clean_pulses(pulses), 38000

    if proto == "Denon":
        word = (addr & 0x1F) | ((cmd & 0xFF) << 5)
        frame = _encode_pd(word, 15, 0, 0, 275, 775, 1900, True)
        pulses = list(frame)
        for _ in range(reps):
            pulses.extend([-45000] + frame)
        return _clean_pulses(pulses), 38000

    raise ValueError("Unsupported protocol: %s" % proto)

def _decode_pd(pulses, start, nbits, bit_m, zero_s, one_s, lsb=True):
    if len(pulses) < start + nbits * 2 + 1:
        return None
    val, idx = 0, start
    for i in range(nbits):
        m, s = pulses[idx], pulses[idx + 1]
        if m <= 0 or s >= 0 or not _match(m, bit_m, 0.35):
            return None
        if _match(s, one_s, 0.32):
            bit = 1
        elif _match(s, zero_s, 0.38):
            bit = 0
        else:
            return None
        val = (val | (bit << i)) if lsb else ((val << 1) | bit)
        idx += 2
    return val

def arduino_snippet(protocol, address=None, command=None, pulses=None, carrier=38000):
    p = str(protocol or "RAW")
    if p in ("NEC", "NEC2"):
        return "IrSender.sendNEC(0x%02X, 0x%02X, 0);" % (address, command)
    if p == "Apple":
        return "IrSender.sendApple(0x%02X, 0x%02X, 0);" % (address & 0xFF, command)
    if p in ("Samsung", "Samsung32"):
        return "IrSender.sendSamsung(0x%02X, 0x%02X, 0);" % (address, command)
    if p in ("Sony12", "Sony15", "Sony20"):
        return "IrSender.sendSony(0x%02X, 0x%02X, 2, %d);" % (address, command, int(p[4:]))
    if p == "RC5":
        return "IrSender.sendRC5(0x%02X, 0x%02X, 0);" % (address, command)
    if p == "RC6":
        return "IrSender.sendRC6(0x%02X, 0x%02X, 0);" % (address, command)
    if p == "Panasonic":
        return "IrSender.sendPanasonic(0x%04X, 0x%02X, 0);" % (address, command)
    if p == "JVC":
        return "IrSender.sendJVC(0x%02X, 0x%02X, 0);" % (address, command)
    if p == "LG":
        return "IrSender.sendLG(0x%02X, 0x%04X, 0);" % (address, command)
    if p == "Denon":
        return "IrSender.sendDenon(0x%02X, 0x%02X, 0);" % (address, command)
    return "IrSender.sendRaw(rawData, %d, %d);" % (len(pulses or []), carrier // 1000)

def decode_ir(pulses, carrier=38000):
    p = _clean_pulses(pulses)
    if len(p) < 6:
        return {"protocol": "RAW", "carrier_hz": carrier, "bits": len(p),
                "arduino_code": arduino_snippet("RAW", pulses=p, carrier=carrier)}
    if len(p) >= 67 and _match(p[0], 9000, 0.25) and _match(p[1], 4500, 0.25):
        v = _decode_pd(p, 2, 32, 560, 560, 1690, True)
        if v is not None:
            a_lo, a_hi, c_lo, c_hi = v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, (v >> 24) & 0xFF
            if (c_lo ^ c_hi) == 0xFF:
                addr = a_lo if (a_lo ^ a_hi) == 0xFF else (a_lo | (a_hi << 8))
                proto = "Apple" if (a_lo | (a_hi << 8)) == 0x87EE else "NEC"
                return {"protocol": proto, "address": addr, "command": c_lo, "bits": 32,
                        "carrier_hz": 38000, "arduino_code": arduino_snippet(proto, addr, c_lo)}
    if len(p) >= 59 and _match(p[0], 9000, 0.25) and _match(p[1], 4500, 0.25):
        v = _decode_pd(p, 2, 28, 550, 550, 1650, False)
        if v is not None:
            addr, cmd, chk = (v >> 20) & 0xFF, (v >> 4) & 0xFFFF, v & 0x0F
            if chk == (((cmd >> 12) + (cmd >> 8) + (cmd >> 4) + cmd) & 0x0F):
                return {"protocol": "LG", "address": addr, "command": cmd, "bits": 28,
                        "carrier_hz": 38000, "arduino_code": arduino_snippet("LG", addr, cmd)}
    if len(p) >= 67 and _match(p[0], 4500, 0.25) and _match(p[1], 4500, 0.25):
        v = _decode_pd(p, 2, 32, 560, 560, 1690, True)
        if v is not None:
            a_lo, a_hi, c_lo, c_hi = v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, (v >> 24) & 0xFF
            if (c_lo ^ c_hi) == 0xFF:
                addr = a_lo if a_lo == a_hi else (a_lo | (a_hi << 8))
                return {"protocol": "Samsung", "address": addr, "command": c_lo, "bits": 32,
                        "carrier_hz": 38000, "arduino_code": arduino_snippet("Samsung", addr, c_lo)}
    if _match(p[0], 2400, 0.25):
        bits, val, idx = 0, 0, 1
        while idx + 1 < len(p) and bits < 20:
            s, m = p[idx], p[idx + 1]
            if s >= 0 or m <= 0 or not _match(s, 600, 0.35):
                break
            if _match(m, 1200, 0.30):
                val |= (1 << bits)
            elif not _match(m, 600, 0.35):
                break
            bits += 1
            idx += 2
        if bits in (12, 15, 20):
            proto = "Sony%d" % bits
            return {"protocol": proto, "address": val >> 7, "command": val & 0x7F, "bits": bits,
                    "carrier_hz": 40000, "arduino_code": arduino_snippet(proto, val >> 7, val & 0x7F)}
    if len(p) >= 99 and _match(p[0], 3500, 0.25) and _match(p[1], 1750, 0.25):
        v = _decode_pd(p, 2, 48, 432, 432, 1296, True)
        if v is not None:
            b2, b3, b4, b5 = (v >> 16) & 0xFF, (v >> 24) & 0xFF, (v >> 32) & 0xFF, (v >> 40) & 0xFF
            if ((b2 ^ b3 ^ b4) & 0xFF) == b5:
                addr = b3 | ((b2 >> 4) << 8)
                return {"protocol": "Panasonic", "address": addr, "command": b4, "bits": 48,
                        "carrier_hz": 37000, "arduino_code": arduino_snippet("Panasonic", addr, b4)}
    if len(p) >= 35 and _match(p[0], 8400, 0.25) and _match(p[1], 4200, 0.25):
        v = _decode_pd(p, 2, 16, 525, 525, 1575, True)
        if v is not None:
            return {"protocol": "JVC", "address": v & 0xFF, "command": (v >> 8) & 0xFF, "bits": 16,
                    "carrier_hz": 38000, "arduino_code": arduino_snippet("JVC", v & 0xFF, (v >> 8) & 0xFF)}
    return {"protocol": "RAW", "carrier_hz": carrier, "bits": len(p),
            "arduino_code": arduino_snippet("RAW", pulses=p, carrier=carrier)}


# ---------- Comprehensive Built-in IR Library (Boards, TVs, Projectors, LEDs, Audio, Media) ----------
IR_LIBRARY = [
    {"cat": "Board", "name": "LG CreateBoard 75TR3DK-B", "proto": "NEC", "buttons": [
        ("Power_Toggle",           "NEC", 0x04, 0x08),
        ("Power_On_Discrete",      "NEC", 0x04, 0xC4),
        ("Power_Off_Discrete",     "NEC", 0x04, 0xC5),
        ("Power_On_Alt1",          "NEC", 0x04, 0xCD),
        ("Power_Off_Alt1",         "NEC", 0x04, 0xCE),
        ("Power_Toggle_Addr08",    "NEC", 0x08, 0x08),
        ("Power_On_Addr08",        "NEC", 0x08, 0xC4),
        ("Power_Off_Addr08",       "NEC", 0x08, 0xC5),
        ("Screen_Mute_Blank",      "NEC", 0x04, 0x5B),
        ("Sleep_Timer",            "NEC", 0x04, 0x0E),
        ("Energy_Saving",          "NEC", 0x04, 0x95),
        ("Input_Menu",             "NEC", 0x04, 0x0B),
        ("HDMI_1",                 "NEC", 0x04, 0xCE),
        ("HDMI_2",                 "NEC", 0x04, 0xCC),
        ("HDMI_3",                 "NEC", 0x04, 0xE9),
        ("HDMI_4",                 "NEC", 0x04, 0xDA),
        ("DisplayPort",            "NEC", 0x04, 0xD2),
        ("RGB_VGA",                "NEC", 0x04, 0xD5),
        ("Vol_Up",                 "NEC", 0x04, 0x02),
        ("Vol_Down",               "NEC", 0x04, 0x03),
        ("Mute",                   "NEC", 0x04, 0x09),
        ("Home",                   "NEC", 0x04, 0x7C),
        ("Home_Alt",               "NEC", 0x04, 0x43),
        ("Settings_Menu",          "NEC", 0x04, 0x45),
        ("Up",                     "NEC", 0x04, 0x40),
        ("Down",                   "NEC", 0x04, 0x41),
        ("Left",                   "NEC", 0x04, 0x07),
        ("Right",                  "NEC", 0x04, 0x06),
        ("OK",                     "NEC", 0x04, 0x44),
        ("Back",                   "NEC", 0x04, 0x28),
        ("Exit",                   "NEC", 0x04, 0x5B),
    ]},
    {"cat": "Board", "name": "Samsung Flip / Signage", "proto": "Samsung", "buttons": [
        ("Power", "Samsung", 0x07, 0x02), ("Power On", "Samsung", 0x07, 0x99),
        ("Power Off", "Samsung", 0x07, 0x98), ("Source", "Samsung", 0x07, 0x01),
        ("HDMI", "Samsung", 0x07, 0x8B), ("Vol +", "Samsung", 0x07, 0x07),
        ("Vol -", "Samsung", 0x07, 0x0B), ("Mute", "Samsung", 0x07, 0x0F),
        ("Home", "Samsung", 0x07, 0x79), ("Menu", "Samsung", 0x07, 0x1A),
    ]},
    {"cat": "TV", "name": "Samsung TV", "proto": "Samsung", "buttons": [
        ("Power", "Samsung", 0x07, 0x02), ("Mute", "Samsung", 0x07, 0x0F),
        ("Vol +", "Samsung", 0x07, 0x07), ("Vol -", "Samsung", 0x07, 0x0B),
        ("Ch +",  "Samsung", 0x07, 0x12), ("Ch -",  "Samsung", 0x07, 0x10),
        ("Source","Samsung", 0x07, 0x01), ("Menu",  "Samsung", 0x07, 0x1A),
        ("Home",  "Samsung", 0x07, 0x79), ("Up",    "Samsung", 0x07, 0x60),
        ("Down",  "Samsung", 0x07, 0x61), ("Left",  "Samsung", 0x07, 0x65),
        ("Right", "Samsung", 0x07, 0x62), ("OK",    "Samsung", 0x07, 0x68),
        ("Back",  "Samsung", 0x07, 0x58),
    ]},
    {"cat": "TV", "name": "LG TV", "proto": "NEC", "buttons": [
        ("Power", "NEC", 0x04, 0x08), ("Mute",  "NEC", 0x04, 0x09),
        ("Vol +", "NEC", 0x04, 0x02), ("Vol -", "NEC", 0x04, 0x03),
        ("Ch +",  "NEC", 0x04, 0x00), ("Ch -",  "NEC", 0x04, 0x01),
        ("Input", "NEC", 0x04, 0x0B), ("Menu",  "NEC", 0x04, 0x43),
        ("OK",    "NEC", 0x04, 0x44), ("Back",  "NEC", 0x04, 0x28),
    ]},
    {"cat": "TV", "name": "Sony Bravia TV", "proto": "Sony12", "buttons": [
        ("Power", "Sony12", 0x01, 0x15), ("Mute",  "Sony12", 0x01, 0x14),
        ("Vol +", "Sony12", 0x01, 0x12), ("Vol -", "Sony12", 0x01, 0x13),
        ("Ch +",  "Sony12", 0x01, 0x10), ("Ch -",  "Sony12", 0x01, 0x11),
        ("Input", "Sony12", 0x01, 0x25), ("Home",  "Sony12", 0x01, 0x60),
    ]},
    {"cat": "TV", "name": "Philips TV", "proto": "RC5", "buttons": [
        ("Power", "RC5", 0x00, 0x0C), ("Mute",  "RC5", 0x00, 0x0D),
        ("Vol +", "RC5", 0x00, 0x10), ("Vol -", "RC5", 0x00, 0x11),
        ("Ch +",  "RC5", 0x00, 0x20), ("Ch -",  "RC5", 0x00, 0x21),
        ("Source","RC5", 0x00, 0x38),
    ]},
    {"cat": "TV", "name": "Panasonic TV", "proto": "Panasonic", "buttons": [
        ("Power", "Panasonic", 0x0080, 0x3D), ("Mute",  "Panasonic", 0x0080, 0x32),
        ("Vol +", "Panasonic", 0x0080, 0x20), ("Vol -", "Panasonic", 0x0080, 0x21),
        ("Ch +",  "Panasonic", 0x0080, 0x34), ("Ch -",  "Panasonic", 0x0080, 0x35),
        ("Input", "Panasonic", 0x0080, 0x05),
    ]},
    {"cat": "TV", "name": "Hisense / TCL / Vizio / Toshiba", "proto": "NEC", "buttons": [
        ("Hisense Power", "NEC", 0xBF00, 0x0D), ("Hisense Vol+", "NEC", 0xBF00, 0x44),
        ("Hisense Vol-",  "NEC", 0xBF00, 0x43), ("Hisense Mute", "NEC", 0xBF00, 0x0E),
        ("TCL Roku Power","NEC", 0xC7EA, 0x17), ("Vizio Power",  "NEC", 0x04,   0x08),
        ("Toshiba Power", "NEC", 0x40,   0x12), ("Toshiba Vol+", "NEC", 0x40,   0x1A),
        ("Toshiba Vol-",  "NEC", 0x40,   0x1E), ("JVC Power",    "JVC", 0x03,   0x17),
    ]},
    {"cat": "Projector", "name": "Epson Projector", "proto": "NEC", "buttons": [
        ("Power",   "NEC", 0x5583, 0x90), ("Source", "NEC", 0x5583, 0x9C),
        ("Freeze",  "NEC", 0x5583, 0x92), ("A/V Mute","NEC",0x5583, 0x93),
        ("Vol +",   "NEC", 0x5583, 0x95), ("Vol -",  "NEC", 0x5583, 0x94),
        ("Menu",    "NEC", 0x5583, 0x97), ("Esc",    "NEC", 0x5583, 0x9B),
    ]},
    {"cat": "Projector", "name": "BenQ / Optoma / NEC / ViewSonic", "proto": "NEC", "buttons": [
        ("BenQ Power",      "NEC", 0x3000, 0x02), ("BenQ Source",     "NEC", 0x3000, 0x04),
        ("BenQ Blank",      "NEC", 0x3000, 0x07), ("BenQ Freeze",     "NEC", 0x3000, 0x03),
        ("Optoma Power",    "NEC", 0xCD32, 0x02), ("Optoma Source",   "NEC", 0xCD32, 0x18),
        ("NEC Proj Power",  "NEC", 0x1818, 0x08), ("NEC Proj Blank",  "NEC", 0x1818, 0x12),
        ("ViewSonic Power", "NEC", 0x83F4, 0x02), ("ViewSonic Blank", "NEC", 0x83F4, 0x07),
    ]},
    {"cat": "LED", "name": "RGB LED Strip (24-Key & 44-Key)", "proto": "NEC", "buttons": [
        ("ON",       "NEC", 0x00, 0x03), ("OFF",      "NEC", 0x00, 0x02),
        ("Bright +", "NEC", 0x00, 0x00), ("Bright -", "NEC", 0x00, 0x01),
        ("Red",      "NEC", 0x00, 0x04), ("Green",    "NEC", 0x00, 0x05),
        ("Blue",     "NEC", 0x00, 0x06), ("White",    "NEC", 0x00, 0x07),
        ("Flash",    "NEC", 0x00, 0x0B), ("Strobe",   "NEC", 0x00, 0x0F),
        ("Fade",     "NEC", 0x00, 0x13), ("Smooth",   "NEC", 0x00, 0x17),
    ]},
    {"cat": "Media", "name": "Apple TV & Roku", "proto": "Apple", "buttons": [
        ("Apple Menu", "Apple", 0x87EE, 0x02), ("Apple Play",  "Apple", 0x87EE, 0x04),
        ("Apple OK",   "Apple", 0x87EE, 0x05), ("Apple Up",    "Apple", 0x87EE, 0x0B),
        ("Apple Down", "Apple", 0x87EE, 0x0D), ("Apple Left",  "Apple", 0x87EE, 0x08),
        ("Apple Right","Apple", 0x87EE, 0x07), ("Roku Home",   "NEC",   0xC7EA, 0x03),
        ("Roku OK",    "NEC",   0xC7EA, 0x2A), ("Roku Back",   "NEC",   0xC7EA, 0x66),
    ]},
    {"cat": "Audio", "name": "Yamaha / Denon / Sony Audio", "proto": "NEC", "buttons": [
        ("Yamaha Power", "NEC",    0x7A, 0x1F), ("Yamaha Vol+", "NEC",    0x7A, 0x1A),
        ("Yamaha Vol-",  "NEC",    0x7A, 0x1B), ("Yamaha Mute", "NEC",    0x7A, 0x1C),
        ("Denon Power",  "Denon",  0x02, 0xE1), ("Denon Vol+",  "Denon",  0x02, 0xF1),
        ("Denon Vol-",   "Denon",  0x02, 0xF2), ("Sony Audio Pwr","Sony12",0x10, 0x15),
    ]},
]

UNIVERSAL_POWER_CODES = [
    ("LG CreateBoard/TV", "NEC",       0x04,   0x08),
    ("LG Discrete Off",   "NEC",       0x04,   0xC5),
    ("LG Addr08 Toggle",  "NEC",       0x08,   0x08),
    ("Samsung TV/Flip",   "Samsung",   0x07,   0x02),
    ("Sony TV",           "Sony12",    0x01,   0x15),
    ("Philips TV",        "RC5",       0x00,   0x0C),
    ("Panasonic TV",      "Panasonic", 0x0080, 0x3D),
    ("Hisense TV",        "NEC",       0xBF00, 0x0D),
    ("Toshiba TV",        "NEC",       0x40,   0x12),
    ("Epson Projector",   "NEC",       0x5583, 0x90),
    ("BenQ Projector",    "NEC",       0x3000, 0x02),
    ("Optoma Projector",  "NEC",       0xCD32, 0x02),
    ("JVC TV",            "JVC",       0x03,   0x17),
]

def parse_flipper_ir_file(path):
    """Parse any Flipper Zero .ir file into a controller dict {'name', 'cat', 'proto', 'buttons', 'path'}."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    buttons, cur = [], {}
    pmap = {"NEC": "NEC", "NECext": "NEC", "NEC42": "NEC", "Samsung32": "Samsung",
            "SIRC": "Sony12", "SIRC15": "Sony15", "SIRC20": "Sony20",
            "RC5": "RC5", "RC5X": "RC5", "RC6": "RC6", "Kaseikyo": "Panasonic", "JVC": "JVC"}

    def flush(d):
        nm = d.get("name", "").strip()
        t = d.get("type", "").strip().lower()
        if not nm or not t:
            return
        if t == "parsed":
            pr = pmap.get(d.get("protocol", "").strip(), "NEC")
            ab = [int(b, 16) for b in d.get("address", "00").split() if b]
            cb = [int(b, 16) for b in d.get("command", "00").split() if b]
            addr = sum(b << (8 * i) for i, b in enumerate(ab[:2]))
            cmd = sum(b << (8 * i) for i, b in enumerate(cb[:2]))
            buttons.append({"name": nm, "type": "parsed", "protocol": pr, "address": addr, "command": cmd})
        elif t == "raw":
            vals = [int(x) for x in d.get("data", "").split() if x.lstrip("+-").isdigit()]
            pulses = _clean_pulses([abs(v) if i % 2 == 0 else -abs(v) for i, v in enumerate(vals)])
            freq = int(d.get("frequency", "38000") or 38000)
            if pulses:
                buttons.append({"name": nm, "type": "raw", "data": pulses, "carrier": freq})

    for line in text.replace("\r\n", "\n").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            if cur.get("name") and cur.get("type"):
                flush(cur)
                cur = {}
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            k = k.strip().lower()
            if k == "name" and cur.get("name"):
                flush(cur)
                cur = {}
            cur[k] = v.strip()
    if cur.get("name"):
        flush(cur)
    base = os.path.splitext(os.path.basename(path))[0].replace("_", " ")
    return {"cat": "Custom .ir", "name": base, "proto": "IRDB", "buttons": buttons, "path": path}

def list_custom_ir_controllers():
    os.makedirs(IR_REMOTES_DIR, exist_ok=True)
    out = []
    for fn in sorted(os.listdir(IR_REMOTES_DIR)):
        if fn.lower().endswith(".ir"):
            try:
                c = parse_flipper_ir_file(os.path.join(IR_REMOTES_DIR, fn))
                if c["buttons"]:
                    out.append(c)
            except Exception:
                continue
    return out

SUB_REMOTES_DIR = os.path.join(HOME, "sub_remotes")

def _shm_dir():
    return "/dev/shm" if os.path.isdir("/dev/shm") else tempfile.gettempdir()

def export_flipper_ir(name, signals):
    """Write a standard Flipper Zero .ir file (type: raw / type: parsed) to IR_REMOTES_DIR."""
    os.makedirs(IR_REMOTES_DIR, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "ikaros_remote"
    path = os.path.join(IR_REMOTES_DIR, safe + ".ir")
    lines = ["Filetype: IR signals file", "Version: 1", "# Exported by IKAROS"]
    for s in signals:
        lines.append("#")
        lines.append("name: %s" % s.get("name", "BTN"))
        if isinstance(s.get("data"), list) and s["data"]:
            lines.append("type: raw")
            lines.append("frequency: %d" % int(s.get("carrier_hz") or 38000))
            lines.append("duty_cycle: 0.330000")
            lines.append("data: " + " ".join(str(int(x)) for x in s["data"]))
        else:
            lines.append("type: parsed")
            lines.append("protocol: %s" % s.get("protocol", "NEC"))
            lines.append("address: %s" % s.get("address", "00 00 00 00"))
            lines.append("command: %s" % s.get("command", "00 00 00 00"))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path

def parse_flipper_sub_file(path):
    """Parse a Flipper Zero .sub Sub-GHz file into a structured dict."""
    info = {"name": os.path.splitext(os.path.basename(path))[0], "path": path,
            "freq": "", "preset": "", "protocol": "", "key": "", "bit": "", "raw_samples": 0}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            s = ln.strip()
            if not s or s.startswith("#") or ":" not in s:
                continue
            k, v = s.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "frequency":
                info["freq"] = v
            elif k == "preset":
                info["preset"] = v
            elif k == "protocol":
                info["protocol"] = v
            elif k == "key":
                info["key"] = v
            elif k == "bit":
                info["bit"] = v
            elif k == "raw_data":
                info["raw_samples"] += len(v.split())
    return info

def list_sub_files(st=None):
    dirs = [SUB_REMOTES_DIR]
    if st:
        dirs.append(os.path.join(profile_dir(st["profile"]), "loot", "sub"))
    out = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith(".sub"):
                try:
                    out.append(parse_flipper_sub_file(os.path.join(d, fn)))
                except Exception:
                    continue
    return out


# ---------- Radio Hardware Drivers (ELKSMART/Ocrustar USB IR + LIRC + NFC + Sub-GHz) ----------
RADIO_DEFAULTS = {
    "ir_backend": "auto", "ir_rx": "/dev/lirc0", "ir_tx": "/dev/lirc1", "ir_carrier": 38000,
    "nfc_device": "tty:AMA0:pn532", "subghz_freq_hz": 433920000.0, "subghz_gdo0": 24, "subghz_gdo2": 25,
}

def radio_cfg(st):
    return {**RADIO_DEFAULTS, **st.get("radio", {})}

def radio_set(st, **kw):
    st.setdefault("radio", {}).update(kw)
    save_state(st)

class OcruIRError(Exception):
    pass

class _JavaPQ:
    def __init__(self):
        self.queue = []

    def offer(self, item):
        self.queue.append(item)
        k = len(self.queue) - 1
        while k > 0:
            p = (k - 1) >> 1
            e = self.queue[p]
            if item.w >= e.w:
                break
            self.queue[k] = e
            k = p
        self.queue[k] = item

    def poll(self):
        if not self.queue:
            return None
        res = self.queue[0]
        x = self.queue.pop()
        if self.queue:
            k, half = 0, len(self.queue) >> 1
            while k < half:
                c = (k << 1) + 1
                child = self.queue[c]
                r = c + 1
                if r < len(self.queue) and child.w > self.queue[r].w:
                    c, child = r, self.queue[r]
                if x.w <= child.w:
                    break
                self.queue[k] = child
                k = c
            self.queue[k] = x
        return res

    def size(self):
        return len(self.queue)

class OcruIR:
    """Verified driver for ELKSMART / Ocrustar USB IR blasters (0x045C:0x0195 & 0x02AA)."""
    OCRU_VID = 0x045C
    OCRU_PIDS = (0x0195, 0x02AA)
    _lock = threading.Lock()

    def __init__(self):
        self.dev = self.ep_in = self.ep_out = self.variant = self.pid = None
        self.handshaked = False

    def _open_usb(self):
        import usb.core, usb.util
        dev = found_pid = None
        for pid in self.OCRU_PIDS:
            dev = usb.core.find(idVendor=self.OCRU_VID, idProduct=pid)
            if dev is not None:
                found_pid = pid
                break
        if dev is None:
            raise OcruIRError("No ELKSMART/Ocrustar USB IR blaster found (045c:0195 / 02aa)")
        try:
            if dev.is_kernel_driver_active(0):
                dev.detach_kernel_driver(0)
        except Exception:
            pass
        try:
            dev.set_configuration()
        except Exception:
            pass
        intf = dev.get_active_configuration()[(0, 0)]
        try:
            usb.util.claim_interface(dev, 0)
        except Exception:
            pass
        ep_in = usb.util.find_descriptor(intf, custom_match=lambda e:
            usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN)
        ep_out = usb.util.find_descriptor(intf, custom_match=lambda e:
            usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT)
        if not ep_in or not ep_out:
            raise OcruIRError("Could not find USB bulk IN/OUT endpoints")
        self.dev, self.ep_in, self.ep_out, self.pid = dev, ep_in, ep_out, found_pid

    def _drain(self):
        while True:
            try:
                self.ep_in.read(64, timeout=25)
            except Exception:
                break

    def ensure_connected(self):
        if self.dev is not None and self.ep_in is not None and self.ep_out is not None:
            return self.variant or ("D226" if self.pid == 0x02AA else "D552")
        return self.connect()

    def connect(self):
        with self._lock:
            self._disconnect_unlocked()
            self._open_usb()
            self._drain()
            ok = False
            for _ in range(3):
                try:
                    self.ep_out.write(bytes([0xFC] * 4), timeout=500)
                except Exception:
                    continue
                for _ in range(5):
                    try:
                        resp = bytes(self.ep_in.read(64, timeout=200))
                    except Exception:
                        resp = None
                    if resp and len(resp) >= 6 and resp[:4] == bytes([0xFC] * 4):
                        self.ep_out.write(bytes([0xFA] * 4), timeout=500)
                        time.sleep(0.08)
                        self._drain()
                        hi, lo = resp[4] & 0xFF, resp[5] & 0xFF
                        if hi == 0x70 and lo == 0x01:
                            self.variant = "D552"
                        elif hi == 0x02 and lo == 0xAA:
                            self.variant = "D226"
                        else:
                            self.variant = "D226" if self.pid == 0x02AA else "D552"
                        self.handshaked = True
                        ok = True
                        break
                if ok:
                    break
            if not ok:
                self.variant = "D226" if self.pid == 0x02AA else "D552"
                self.handshaked = False
            return self.variant

    def _disconnect_unlocked(self):
        if self.dev is not None:
            try:
                import usb.util
                usb.util.release_interface(self.dev, 0)
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass
        self.dev = self.ep_in = self.ep_out = None

    def disconnect(self):
        with self._lock:
            self._disconnect_unlocked()

    def learn(self, timeout=20, stop_event=None):
        with self._lock:
            if not self.dev:
                self._open_usb()
            self._drain()
            try:
                self.ep_out.write(bytes([0xFE] * 4), timeout=500)
            except Exception as e:
                self._disconnect_unlocked()
                raise OcruIRError("USB write failed: %s" % e)
            header, buf, exp = bytearray(), bytearray(), None
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if stop_event and stop_event.is_set():
                    break
                try:
                    chunk = bytes(self.ep_in.read(64, timeout=200))
                except Exception:
                    continue
                if not chunk:
                    continue
                if exp is None:
                    header += chunk
                    idx = header.find(bytes([0xFE] * 4))
                    if idx >= 0 and len(header) >= idx + 6:
                        exp = ((header[idx + 4] & 0xFF) << 8) | (header[idx + 5] & 0xFF)
                        buf = bytearray(header[idx + 6:])
                        if exp > 0 and len(buf) >= exp:
                            break
                    continue
                buf.extend(chunk)
                if len(buf) >= exp:
                    break
            try:
                self.ep_out.write(bytes([0xFD] * 4), timeout=500)
                time.sleep(0.05)
                self._drain()
            except Exception:
                pass
            if stop_event and stop_event.is_set():
                raise OcruIRError("Cancelled")
            if exp is None or len(buf) < exp:
                raise OcruIRError("Timed out waiting for IR signal (point remote close to IR blaster)")
            return self._parse_learn(bytes(buf[:exp]))

    @staticmethod
    def _parse_learn(raw):
        pulses, carry, mark = [], 0, True
        for b in raw:
            v = b & 0xFF
            if v == 0xFF:
                carry += 0xFF0
                continue
            t = v * 16 + carry
            carry = 0
            pulses.append(t if mark else -t)
            mark = not mark
        return _clean_pulses(pulses)

    def transmit(self, pulses, freq=38000):
        with self._lock:
            if not self.dev:
                self._open_usb()
            self._drain()
            frames = self._encode_ir(pulses, freq)
            try:
                for frame in frames:
                    self.ep_out.write(frame, timeout=500)
                    time.sleep(0.002)
            except Exception as e:
                self._disconnect_unlocked()
                raise OcruIRError("USB TX error: %s" % e)
            time.sleep(0.06)
            ack = b""
            try:
                ack = bytes(self.ep_in.read(64, timeout=300))
            except Exception:
                pass
            return ack

    def _encode_ir(self, pulses, freq):
        pat = [abs(int(v)) for v in pulses]
        rc = self._compress_pulses(pat)
        payload = self._huffman_encode(rc) if self.variant == "D226" else rc
        f = (int(freq) + 0x7FFFF) & 0xFFFFFF
        msg = bytearray([0xFF] * 4)
        msg.append(self._mangle_byte(f >> 8))
        msg.append(self._mangle_byte(f >> 16))
        msg.append(self._mangle_byte(f))
        msg.append(self._mangle_byte(len(payload) >> 8))
        msg.append(self._mangle_byte(len(payload)))
        msg.extend(payload)
        frames, o = [], 0
        while o < len(msg):
            c = min(62, len(msg) - o)
            if c == 62:
                buf = bytearray(63)
                buf[:62] = msg[o:o + 62]
                buf[62] = self._checksum62(buf)
                frames.append(bytes(buf))
            else:
                frames.append(bytes(msg[o:o + c]))
            o += c
        return frames

    @staticmethod
    def _mangle_byte(v):
        val, r = v & 0xFF, 0
        for _ in range(8):
            r = (r << 1) | (val & 1)
            val >>= 1
        return (~r) & 0xFF

    @classmethod
    def _checksum62(cls, buf):
        s = sum(b & 0xFF for b in buf[:62])
        return cls._mangle_byte((s & 0xF0) | ((s >> 8) & 0x0F))

    @staticmethod
    def _compress_value(v):
        if v <= 2032:
            q = v if v in (0, 1) else int(v / 16.0 + 0.5)
            return [q & 0xFF]
        out, x = [], int(v)
        while True:
            b = x & 0x7F
            x >>= 7
            if x:
                b |= 0x80
            if (b & 0xFF) == 0xFF:
                b = 0xFE
            out.append(b & 0xFF)
            if not x:
                break
        return out

    @classmethod
    def _compress_pulses(cls, pat):
        pulses, i = [], 0
        while i < len(pat):
            on = max(0, pat[i])
            off = max(0, pat[i + 1]) if i + 1 < len(pat) else 10000
            pulses.append((on, off))
            i += 2
        if not pulses:
            return b""
        top2 = [p for p, _ in collections.Counter(pulses).most_common(2)]
        if len(top2) == 1:
            top2.append(top2[0])
        top2.sort(key=lambda x: x[0] + x[1])
        pair0, pair1 = top2[0], top2[1]
        out = []
        out.extend(cls._compress_value(pair1[0]))
        out.extend(cls._compress_value(pair1[1]))
        out.extend(cls._compress_value(pair0[0]))
        out.extend(cls._compress_value(pair0[1]))
        out.extend([0xFF, 0xFF, 0xFF])
        for p in pulses:
            if p == pair0:
                out.append(0x00)
            elif p == pair1:
                out.append(0x01)
            else:
                out.extend(cls._compress_value(p[0]))
                out.extend(cls._compress_value(p[1]))
        return bytes(out)

    @staticmethod
    def _huffman_encode(raw):
        if not raw:
            return raw
        freq = [0] * 256
        for b in raw:
            freq[b & 0xFF] += 1

        class N:
            def __init__(self, w): self.w = w

        class L(N):
            def __init__(self, w, sym): super().__init__(w); self.sym = sym

        class B(N):
            def __init__(self, l, r): super().__init__(l.w + r.w); self.l, self.r = l, r

        pq = _JavaPQ()
        for i in range(256):
            if freq[i] > 0:
                pq.offer(L(freq[i], i))
        if pq.size() == 0:
            return raw
        while pq.size() > 1:
            pq.offer(B(pq.poll(), pq.poll()))
        codes = []

        def bc(n, p=""):
            if isinstance(n, L):
                codes.append((n.sym, n.w, p or "0"))
            elif isinstance(n, B):
                bc(n.l, p + "0")
                bc(n.r, p + "1")

        bc(pq.poll(), "")
        codes.sort(key=lambda e: e[0])
        cm = {s: b for s, _, b in codes}
        out = [(len(codes) >> 8) & 0xFF, len(codes) & 0xFF]
        for s, w, _ in codes:
            out.extend([s & 0xFF, (w >> 8) & 0xFF, w & 0xFF])
        bs = "".join(cm[b & 0xFF] for b in raw)
        pad = (8 - len(bs) % 8) % 8
        if pad > 0:
            bs += "0" * pad
        out.append(pad & 0xFF)
        for i in range(0, len(bs), 8):
            out.append(int(bs[i:i + 8], 2))
        return bytes(out)

_OCRU = OcruIR()
_OCRU_CACHE = [0.0, False]

def ocru_available(force=False):
    now = time.monotonic()
    if not force and (now - _OCRU_CACHE[0]) < 4.0:
        return _OCRU_CACHE[1]
    ok = False
    try:
        import usb.core
        ok = any(usb.core.find(idVendor=OcruIR.OCRU_VID, idProduct=pid) is not None
                 for pid in OcruIR.OCRU_PIDS)
    except Exception:
        ok = False
    _OCRU_CACHE[0], _OCRU_CACHE[1] = now, ok
    return ok

def ocru_listen(timeout=20, stop_event=None):
    try:
        import usb.core  # noqa: F401
    except ImportError:
        return None, "pyusb is not installed (sudo apt install python3-usb)"
    try:
        _OCRU.ensure_connected()
        return _OCRU.learn(timeout=timeout, stop_event=stop_event), None
    except OcruIRError as e:
        return None, str(e)
    except Exception as e:
        _OCRU.disconnect()
        return None, "USB error: %s" % e

def ocru_send(pulses, freq=38000):
    try:
        import usb.core  # noqa: F401
    except ImportError:
        return False, "pyusb is not installed", b""
    try:
        _OCRU.ensure_connected()
        ack = _OCRU.transmit(pulses, freq)
        return True, None, ack
    except OcruIRError as e:
        return False, str(e), b""
    except Exception as e:
        _OCRU.disconnect()
        return False, "USB error: %s" % e, b""

def lirc_devices():
    return sorted(glob.glob("/dev/lirc*"))

def ir_listen_lirc(dev, timeout=20):
    try:
        p = subprocess.run(["ir-ctl", "-d", dev, "--receive", "--mode2", "--oneshot"],
                           capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return None, "ir-ctl is not installed"
    except subprocess.TimeoutExpired:
        return None, "timed out waiting for signal"
    except OSError as e:
        return None, str(e)
    pulses = []
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("pulse", "space"):
            try:
                v = int(parts[1])
                pulses.append(v if parts[0] == "pulse" else -v)
            except ValueError:
                continue
    pulses = _clean_pulses(pulses)
    return (pulses, None) if pulses else (None, p.stderr.strip() or "no signal received")

def ir_send_lirc(pulses, dev, carrier=38000):
    clean = _clean_pulses(pulses)
    if not clean:
        return False, "empty pulse sequence"
    body = "carrier %d\n" % int(carrier or 38000) + "\n".join(("+%d" % v) if v > 0 else ("%d" % v) for v in clean)
    path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write(body)
            path = f.name
        p = subprocess.run(["ir-ctl", "-d", dev, "--send=" + path], capture_output=True, text=True, timeout=10)
        return p.returncode == 0, (p.stderr.strip() or p.stdout.strip() or None)
    except Exception as e:
        return False, str(e)
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

def active_ir_backend(cfg):
    b = cfg.get("ir_backend", "auto")
    if b in ("ocru", "lirc"):
        return b
    return "ocru" if ocru_available() else "lirc"

def ir_listen(cfg, timeout=20, stop_event=None):
    if active_ir_backend(cfg) == "ocru":
        return ocru_listen(timeout=timeout, stop_event=stop_event)
    return ir_listen_lirc(cfg["ir_rx"], timeout=timeout)

def ir_send(pulses, cfg, carrier=None, repeats=1):
    freq = int(carrier or cfg.get("ir_carrier") or 38000)
    reps = max(1, min(10, int(repeats or 1)))
    last_ack = b""
    for i in range(reps):
        if active_ir_backend(cfg) == "ocru":
            ok, err, ack = ocru_send(pulses, freq=freq)
            last_ack = ack
        else:
            ok, err = ir_send_lirc(pulses, cfg["ir_tx"], carrier=freq)
        if not ok:
            return False, err, last_ack
        if i + 1 < reps:
            time.sleep(0.08)
    return True, None, last_ack


# ---------- State, Profiles, Signals & Custom Commands ----------
def valid_name(n):
    return bool(n) and len(n) <= 40 and all(c.isalnum() or c in "-_." for c in n)

def profile_dir(name):
    return os.path.join(PROFILES, name)

def ensure_profile(name):
    for s in SUBDIRS:
        os.makedirs(os.path.join(profile_dir(name), s), exist_ok=True)
    os.makedirs(os.path.join(profile_dir(name), "loot", "nmap"), exist_ok=True)
    os.makedirs(os.path.join(profile_dir(name), "loot", "wifi"), exist_ok=True)
    os.makedirs(os.path.join(profile_dir(name), "loot", "bt"), exist_ok=True)
    os.makedirs(os.path.join(profile_dir(name), "loot", "eth"), exist_ok=True)
    os.makedirs(IR_REMOTES_DIR, exist_ok=True)

_OUI_CACHE = None
_CAM_KEYWORDS = ("hikvision", "dahua", "wyze", "reolink", "ring", "arlo", "espressif",
                 "tuya", "axis", "ezviz", "amcrest", "blink", "xiaomi", "tp-link", "ubiquiti", "foscam")

def lookup_oui(mac):
    """Fast local IEEE OUI vendor lookup + camera/IoT hint."""
    global _OUI_CACHE
    if _OUI_CACHE is None:
        _OUI_CACHE = {}
        for p in ("/usr/share/arp-scan/ieee-oui.txt", "/etc/aircrack-ng/airodump-ng-oui.txt"):
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8", errors="replace") as f:
                        for line in f:
                            if not line or line.startswith("#"):
                                continue
                            parts = line.split("\t", 1)
                            if len(parts) == 2 and len(parts[0].strip()) >= 6:
                                _OUI_CACHE[parts[0].strip()[:6].upper()] = parts[1].strip()
                    if _OUI_CACHE:
                        break
                except OSError:
                    pass
    key = re.sub(r"[^0-9A-Fa-f]", "", str(mac or ""))[:6].upper()
    vendor = _OUI_CACHE.get(key, "")
    cam = any(k in vendor.lower() for k in _CAM_KEYWORDS) if vendor else False
    return vendor, cam

def load_state():
    try:
        with open(STATE) as f:
            st = json.load(f)
        if valid_name(st.get("profile", "")):
            return st
    except (OSError, ValueError):
        pass
    return {"profile": "default"}

def save_state(st):
    os.makedirs(HOME, exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(st, f, indent=2)

def list_profiles():
    os.makedirs(PROFILES, exist_ok=True)
    return sorted(d for d in os.listdir(PROFILES) if os.path.isdir(profile_dir(d)))

def reset_profile(name):
    shutil.rmtree(profile_dir(name), ignore_errors=True)
    ensure_profile(name)

def signals_dir(st):
    return os.path.join(profile_dir(st["profile"]), "signals")

def list_signals(st, kind=None):
    d = signals_dir(st)
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, fn)) as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if kind and rec.get("kind") != kind:
            continue
        out.append(rec)
    return out

def save_signal(st, kind, name, data, extra=None):
    if not valid_name(name):
        return False, "use letters, numbers, -, _, . (max 40)"
    rec = {"kind": kind, "name": name, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "data": data}
    if extra:
        rec.update(extra)
    if kind == "ir" and isinstance(data, list) and "decoded" not in rec:
        rec["decoded"] = decode_ir(data, rec.get("carrier_hz") or 38000)
        rec.setdefault("carrier_hz", rec["decoded"].get("carrier_hz", 38000))
    os.makedirs(signals_dir(st), exist_ok=True)
    with open(os.path.join(signals_dir(st), name + ".json"), "w") as f:
        json.dump(rec, f, indent=2)
    return True, None

def delete_signal(st, name):
    try:
        os.remove(os.path.join(signals_dir(st), os.path.basename(name) + ".json"))
        return True
    except OSError:
        return False

def load_custom_cmds():
    try:
        with open(CUSTOM_CMDS_FILE) as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
    except (OSError, ValueError):
        pass
    return [
        {"name": "ARP Scan LAN", "cmd": "sudo arp-scan --localnet", "desc": "Discover devices on LAN", "interactive": False},
        {"name": "Airodump All Bands (wlan1)", "cmd": "sudo airodump-ng --band abg wlan1", "desc": "Interactive 2.4+5GHz Wi-Fi scan", "interactive": True},
        {"name": "Check USB Devices", "cmd": "lsusb", "desc": "List connected USB hardware", "interactive": False},
    ]

def save_custom_cmds(cmds):
    os.makedirs(HOME, exist_ok=True)
    with open(CUSTOM_CMDS_FILE, "w") as f:
        json.dump(cmds, f, indent=2)


# ---------- Crash-Safe, Resize-Safe Flipper TUI Primitives ----------
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")

def _clean_tty_text(s):
    s = _ANSI_RE.sub("", str(s))
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)

def put(scr, y, x, text, attr=0):
    try:
        h, w = scr.getmaxyx()
        if y < 0 or y >= h or x >= w or w <= 1:
            return
        scr.addstr(y, x, _clean_tty_text(text)[: max(0, w - x - 1)], attr)
    except curses.error:
        pass

FONT = {
    "I": ("#####", "..#..", "..#..", "..#..", "#####"),
    "K": ("#...#", "#..#.", "###..", "#..#.", "#...#"),
    "A": (".###.", "#...#", "#####", "#...#", "#...#"),
    "R": ("####.", "#...#", "####.", "#..#.", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", ".###."),
    "S": (".####", "#....", ".###.", "....#", "####."),
}
WORD = "IKAROS"

def utf_locale():
    loc = (os.environ.get("LC_ALL") or os.environ.get("LC_CTYPE") or os.environ.get("LANG") or "").upper()
    return "UTF" in loc

GLYPHS = {"arrow": "\u25b8", "ok": "\u25cf", "no": "\u25cb",
          "home": ["\u25c9", "\u223f", "\u25c8", "\u2316", "\u25a3", "\u2726", "\u25a6", "\u25eb", "\u2301", "\u25d0", "\u2699", "\u25a4", "\u23fb", "\u2715"]} if utf_locale() else \
         {"arrow": ">", "ok": "*", "no": "-",
          "home": ["o", "~", "B", "N", "#", "+", "S", "W", "!", "@", "%", "i", "P", "x"]}

def draw_frame(scr, y0, y1, x0, x1):
    hc, vc, c = ("\u2500", "\u2502", ("\u250c", "\u2510", "\u2514", "\u2518")) if utf_locale() else ("-", "|", ("+", "+", "+", "+"))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    put(scr, y0, x0, c[0] + hc * (x1 - x0 - 1) + c[1])
    put(scr, y1, x0, c[2] + hc * (x1 - x0 - 1) + c[3])
    for y in range(y0 + 1, y1):
        put(scr, y, x0, vc)
        put(scr, y, x1, vc)

def draw_logo(scr, y, n=len(WORD)):
    dot = "\u25cf" if utf_locale() else "o"
    rows = [" ".join(FONT[c][r] for c in WORD[:n]).replace("#", dot).replace(".", " ") for r in range(5)]
    x = max(0, (scr.getmaxyx()[1] - 35) // 2)
    for r, row in enumerate(rows):
        put(scr, y + r, x, row, curses.color_pair(1) | curses.A_BOLD)
    put(scr, y + 5, x + 23, "v" + VERSION + " by IO-S", curses.A_DIM)
    return y + 7

def splash(scr):
    if scr.getmaxyx()[0] < 10:
        return
    for n in range(1, len(WORD) + 1):
        scr.erase()
        draw_logo(scr, max(0, scr.getmaxyx()[0] // 2 - 3), n)
        scr.refresh()
        curses.napms(65)
    curses.napms(140)

_STAT_PREV = [None, None]
_TEL_CACHE = [0.0, {}]

def sys_telemetry(force=False):
    """Lightweight CPU %, CPU temp (C), RAM MB, and load average reader."""
    now = time.monotonic()
    if not force and (now - _TEL_CACHE[0]) < 1.5 and _TEL_CACHE[1]:
        return _TEL_CACHE[1]
    t = {}
    try:
        raw = open("/sys/class/thermal/thermal_zone0/temp").read().strip()
        t["temp_c"] = int(raw) / 1000.0
    except Exception:
        t["temp_c"] = None
    try:
        parts = [int(x) for x in open("/proc/stat").readline().split()[1:8]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        tot = sum(parts)
        if _STAT_PREV[0] is not None and tot > _STAT_PREV[0]:
            dt, di = tot - _STAT_PREV[0], idle - _STAT_PREV[1]
            t["cpu_pct"] = max(0.0, min(100.0, 100.0 * (dt - di) / dt))
        _STAT_PREV[0], _STAT_PREV[1] = tot, idle
    except Exception:
        pass
    try:
        t["load"] = open("/proc/loadavg").read().split()[0]
    except Exception:
        pass
    try:
        mem = {l.split(":")[0]: int(l.split(":")[1].split()[0]) // 1024 for l in open("/proc/meminfo")}
        t["ram_used"] = mem["MemTotal"] - mem["MemAvailable"]
        t["ram_total"] = mem["MemTotal"]
        t["ram_pct"] = int(round(100.0 * t["ram_used"] / max(1, t["ram_total"])))
    except Exception:
        pass
    _TEL_CACHE[0], _TEL_CACHE[1] = now, t
    return t

def telemetry_bar():
    t = sys_telemetry()
    bits = []
    if "cpu_pct" in t:
        bits.append("CPU:%d%%" % round(t["cpu_pct"]))
    elif "load" in t:
        bits.append("LOAD:%s" % t["load"])
    if t.get("temp_c") is not None:
        bits.append("%.1fC" % t["temp_c"])
    if "ram_used" in t:
        bits.append("RAM:%d/%dM(%d%%)" % (t["ram_used"], t["ram_total"], t["ram_pct"]))
    return " | ".join(bits)

def _tornet_running():
    try:
        return subprocess.run(["pgrep", "-f", "tornet.*--interval"], capture_output=True, timeout=2).returncode == 0
    except Exception:
        return False

def start_tornet_bg(st=None):
    """Ensure tor is active and launch tornet in the background on IKAROS startup."""
    if not which_cached("tornet"):
        return False
    if _tornet_running():
        return True
    try:
        subprocess.run(sudo_prefix() + ["systemctl", "start", "tor"], capture_output=True, timeout=8)
    except Exception:
        pass
    logp = os.path.join(profile_dir((st or {"profile": "default"})["profile"]), "logs", "tornet.log")
    os.makedirs(os.path.dirname(logp), exist_ok=True)
    try:
        f = open(logp, "ab")
        p = subprocess.Popen(
            ["tornet", "--interval", "15", "--count", "0"],
            stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True
        )
        BG_PROCS["tornet"] = p
        return True
    except Exception:
        return False

def stop_tornet_bg():
    p = BG_PROCS.pop("tornet", None)
    if p and p.poll() is None:
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception:
            p.terminate()
    try:
        subprocess.run(["pkill", "-f", "tornet.*--interval"], capture_output=True, timeout=3)
    except Exception:
        pass

def header(scr, st, title):
    w = scr.getmaxyx()[1]
    tel = telemetry_bar()
    tor_tag = "[TOR] " if _tornet_running() else ""
    if w < 62:
        t = sys_telemetry()
        mini = ("%d%% %.0fC" % (round(t.get("cpu_pct", 0)), t["temp_c"])) if t.get("temp_c") is not None else ""
        right = (" " + tor_tag + mini + " ").strip()
    else:
        right = (" " + tor_tag + tel + " | prof:" + st["profile"] + " ") if tel else (" " + tor_tag + "prof:" + st["profile"] + " ")
        if os.environ.get("TMUX"):
            right = "[SPLIT]" + right
    left = " IKAROS > " + title
    if len(left) + len(right) >= w:
        right = ""
    bar = left.ljust(max(0, w - len(right) - 1)) + right
    put(scr, 0, 0, bar, curses.A_REVERSE | curses.A_BOLD)

def menu(scr, st, title, items, footer="1-9 quick  Up/Down move  Enter select  q back  ! shell", logo=False, start=0,
         icons=None, frame=True):
    if not items:
        return None
    g = GLYPHS
    sel = max(0, min(start, len(items) - 1))
    top = 0
    try:
        curses.flushinp()
    except curses.error:
        pass
    scr.clear()
    while True:
        scr.erase()
        h, w = scr.getmaxyx()
        phone = w < 70
        header(scr, st, title)
        framed = frame and h >= 10 and w >= 46
        if framed:
            draw_frame(scr, 1, h - 2, 1, w - 2)
        x0 = 3 if framed else 1
        y0 = draw_logo(scr, 3 if framed else 2) if logo and h >= 24 and w >= 44 else 2
        reserve_bottom = (4 if phone else 3) if framed else (3 if phone else 2)
        rows = max(1, h - y0 - reserve_bottom)
        top = min(top, sel) if sel < top else max(top, sel - rows + 1)
        lbl_w = 18 if phone else 24
        for n, (label, hint, ok) in enumerate(items[top:top + rows]):
            i = top + n
            attr = curses.A_REVERSE if i == sel else 0
            cursor = (g["arrow"] + " ") if i == sel else "  "
            num = ("%d." % (i + 1)) if i < 9 else "  "
            icon = (icons[i] + " ") if (not phone and icons and i < len(icons)) else ""
            status = g["ok"] if ok else g["no"]
            prefix = cursor + num + icon + status + " "
            put(scr, y0 + n, x0, prefix + str(label)[:lbl_w].ljust(lbl_w), attr)
            if not phone:
                put(scr, y0 + n, x0 + len(prefix) + lbl_w + 1, str(hint), curses.A_DIM if ok else curses.color_pair(3))
        if phone and 0 <= sel < len(items):
            put(scr, h - (3 if framed else 2), x0, "> " + str(items[sel][1]), curses.A_DIM)
        foot_txt = "1-9 tap | Enter | q back" if phone else footer
        put(scr, h - 1, 1, foot_txt, curses.A_DIM)
        scr.refresh()
        k = scr.getch()
        if k == curses.KEY_RESIZE:
            continue
        if ord("1") <= k <= ord("9"):
            idx = k - ord("1")
            if idx < len(items):
                return idx
        if k in (curses.KEY_UP, ord("k")):
            sel = (sel - 1) % len(items)
        elif k in (curses.KEY_DOWN, ord("j")):
            sel = (sel + 1) % len(items)
        elif k == curses.KEY_PPAGE:
            sel = max(0, sel - rows)
        elif k == curses.KEY_NPAGE:
            sel = min(len(items) - 1, sel + rows)
        elif k in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord("l")):
            return sel
        elif k == ord("!"):
            quick_shell_prompt(scr, st)
        elif k in (27, ord("q"), curses.KEY_LEFT, ord("h")):
            return None

def prompt(scr, label, default=""):
    buf = str(default or "")
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    try:
        while True:
            h, w = scr.getmaxyx()
            scr.move(max(0, h - 2), 0)
            scr.clrtoeol()
            put(scr, h - 2, 1, label + buf, curses.A_BOLD)
            try:
                scr.move(h - 2, min(w - 1, 1 + len(label) + len(buf)))
            except curses.error:
                pass
            scr.refresh()
            k = scr.getch()
            if k == curses.KEY_RESIZE:
                continue
            if k in (10, 13, curses.KEY_ENTER):
                return buf.strip()
            if k == 27:
                return None
            if k in (curses.KEY_BACKSPACE, 127, 8):
                buf = buf[:-1]
            elif 32 <= k < 127:
                buf += chr(k)
    finally:
        try:
            curses.curs_set(0)
        except curses.error:
            pass

def confirm(scr, text):
    """Selection-based Yes/No menu (iOS/SSH friendly — no stuck typing prompt!)."""
    sel = 0
    opts = [("Yes", "Confirm and continue"), ("No", "Cancel and go back")]
    try:
        curses.flushinp()
    except curses.error:
        pass
    scr.clear()
    while True:
        scr.erase()
        h, w = scr.getmaxyx()
        if h >= 8 and w >= 24:
            draw_frame(scr, 1, h - 2, 1, w - 2)
        put(scr, 0, 0, " IKAROS > Confirm".ljust(max(0, w - 1)), curses.A_REVERSE | curses.A_BOLD)
        put(scr, 3, 3, text, curses.A_BOLD)
        for i, (lbl, hint) in enumerate(opts):
            attr = curses.A_REVERSE if i == sel else 0
            cur = (GLYPHS["arrow"] + " ") if i == sel else "  "
            put(scr, 6 + i, 4, cur + lbl.ljust(8) + "  " + hint, attr)
        put(scr, h - 1, 1, "Up/Down move   Enter select   y=Yes   n/q=No", curses.A_DIM)
        scr.refresh()
        k = scr.getch()
        if k == curses.KEY_RESIZE:
            continue
        if k in (curses.KEY_UP, curses.KEY_DOWN, ord("j"), ord("k"), 9):
            sel = 1 - sel
        elif k in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT, ord("l")):
            return sel == 0
        elif k in (ord("y"), ord("Y")):
            return True
        elif k in (ord("n"), ord("N"), ord("q"), 27, curses.KEY_LEFT, ord("h")):
            return False

def message(scr, st, title, lines):
    text_lines = [str(l) for l in lines]
    off = 0
    try:
        curses.flushinp()
    except curses.error:
        pass
    scr.clear()
    while True:
        scr.erase()
        h, w = scr.getmaxyx()
        header(scr, st, title)
        if h >= 10 and w >= 30:
            draw_frame(scr, 1, h - 2, 1, w - 2)
        rows = max(1, h - 5)
        for n, l in enumerate(text_lines[off:off + rows]):
            put(scr, 3 + n, 3, l)
        foot = "Up/Down scroll   Enter/q close" if len(text_lines) > rows else "Press Enter or q to continue"
        put(scr, h - 1, 1, foot, curses.A_DIM)
        scr.refresh()
        k = scr.getch()
        if k == curses.KEY_RESIZE:
            continue
        if k in (curses.KEY_UP, ord("k")):
            off = max(0, off - 1)
        elif k in (curses.KEY_DOWN, ord("j")):
            off = min(max(0, len(text_lines) - rows), off + 1)
        elif k == curses.KEY_PPAGE:
            off = max(0, off - rows)
        elif k == curses.KEY_NPAGE:
            off = min(max(0, len(text_lines) - rows), off + rows)
        else:
            return

def external(scr, argv, pause=True):
    """Run an interactive command with real terminal, always restoring curses safely."""
    curses.def_prog_mode()
    curses.endwin()
    try:
        subprocess.call(argv)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        print("Error:", e)
    if pause:
        try:
            input("\n[Press Enter to return to IKAROS...]")
        except (EOFError, KeyboardInterrupt):
            pass
    curses.reset_prog_mode()
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    scr.clear()
    scr.refresh()

def run_command(scr, st, title, argv, logfile=None, shell=False):
    """Stream command output in a crash-safe, bounded-memory viewer; cleanly kills process group on q."""
    try:
        p = subprocess.Popen(
            argv, shell=shell, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, errors="replace", bufsize=1, start_new_session=True
        )
    except OSError as e:
        message(scr, st, title, ["Could not start command:", str(e)])
        return None
    q = queue.Queue()

    def reader():
        try:
            for line in p.stdout:
                clean = _clean_tty_text(line.rstrip("\n").replace("\r", "").expandtabs(4))
                q.put(clean)
        except Exception:
            pass
        q.put(None)

    threading.Thread(target=reader, daemon=True).start()
    log = None
    if logfile:
        os.makedirs(os.path.dirname(logfile), exist_ok=True)
        log = open(logfile, "a", encoding="utf-8", errors="replace")
    lines = collections.deque(maxlen=4000)
    done, rc, off = False, None, 0
    cmd_str = argv if isinstance(argv, str) else shlex.join(argv)
    try:
        curses.flushinp()
    except curses.error:
        pass
    scr.clear()
    scr.timeout(100)
    try:
        while True:
            try:
                for _ in range(120):
                    item = q.get_nowait()
                    if item is None:
                        done, rc = True, p.wait()
                        break
                    lines.append(item)
                    if log:
                        log.write(item + "\n")
            except queue.Empty:
                pass
            scr.erase()
            h, _ = scr.getmaxyx()
            header(scr, st, title)
            put(scr, 2, 1, "$ " + cmd_str, curses.A_BOLD)
            rows = max(1, h - 6)
            buf = list(lines)
            end = max(0, len(buf) - off)
            for n, l in enumerate(buf[max(0, end - rows):end]):
                put(scr, 4 + n, 1, l)
            status = "RUNNING..." if not done else "DONE (exit %s)%s" % (rc, " | saved: " + os.path.basename(logfile) if logfile else "")
            put(scr, h - 2, 1, status, curses.color_pair(2) if done and rc == 0 else curses.A_BOLD)
            put(scr, h - 1, 1, "q / x / Esc STOP & BACK   Up/Down PgUp/PgDn scroll", curses.A_DIM)
            scr.refresh()
            k = scr.getch()
            if k == curses.KEY_RESIZE:
                continue
            if k in (ord("q"), ord("x"), 27):
                break
            elif k in (curses.KEY_UP, ord("k")):
                off = min(off + 1, max(0, len(buf) - 1))
            elif k in (curses.KEY_DOWN, ord("j")):
                off = max(0, off - 1)
            elif k == curses.KEY_PPAGE:
                off = min(off + rows, max(0, len(buf) - 1))
            elif k == curses.KEY_NPAGE:
                off = max(0, off - rows)
    finally:
        scr.timeout(-1)
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                p.wait(timeout=1.5)
            except Exception:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:
                    pass
        if log:
            log.close()
    return rc

def quick_shell_prompt(scr, st):
    cmd = prompt(scr, "Run shell command: ")
    if not cmd:
        return
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log = os.path.join(profile_dir(st["profile"]), "logs", "%s-shell.log" % stamp)
    run_command(scr, st, "Quick Shell", cmd, logfile=log, shell=True)

def sudo_prefix():
    return [] if getattr(os, "geteuid", lambda: 1)() == 0 else ["sudo"]


# ---------- 1. INFRARED STUDIO (Record, Replay, Full Library + Custom .ir Controllers) ----------
def ir_record_live(scr, st, cfg, timeout=20):
    stop_ev = threading.Event()
    res = {"done": False, "pulses": None, "err": None}

    def worker():
        p, e = ir_listen(cfg, timeout=timeout, stop_event=stop_ev)
        res["pulses"], res["err"], res["done"] = p, e, True

    threading.Thread(target=worker, daemon=True).start()
    t0 = time.monotonic()
    scr.timeout(120)
    try:
        while not res["done"]:
            rem = max(0, int(timeout - (time.monotonic() - t0)))
            scr.erase()
            h, w = scr.getmaxyx()
            header(scr, st, "Infrared > Record")
            if h >= 10 and w >= 30:
                draw_frame(scr, 1, h - 2, 1, w - 2)
            backend = active_ir_backend(cfg).upper()
            dots = "." * (int(time.monotonic() * 3) % 4)
            put(scr, 4, 4, "LISTENING FOR IR SIGNAL" + dots, curses.color_pair(2) | curses.A_BOLD)
            put(scr, 6, 4, "Hardware: " + backend + (" (ELKSMART 045c:0195)" if backend == "OCRU" else " (" + cfg["ir_rx"] + ")"))
            put(scr, 8, 4, "Point your remote close to the IR receiver and press a button.")
            put(scr, 10, 4, "Time remaining: %2ds" % rem, curses.A_BOLD)
            put(scr, h - 1, 1, "Press q or Esc to cancel", curses.A_DIM)
            scr.refresh()
            k = scr.getch()
            if k in (ord("q"), 27):
                stop_ev.set()
                break
    finally:
        scr.timeout(-1)
    for _ in range(20):
        if res["done"]:
            break
        time.sleep(0.05)
    return res["pulses"], res["err"]

def _send_controller_button(scr, st, cfg, ctrl_name, btn):
    if isinstance(btn, tuple):
        nm, pr, ad, cm = btn
        pulses, freq = encode_ir_protocol(pr, ad, cm)
        label = "%s (%s 0x%X:0x%X)" % (nm, pr, ad, cm)
    elif btn.get("type") == "raw":
        nm, pulses, freq = btn["name"], btn["data"], btn.get("carrier", 38000)
        label = "%s (RAW %dHz)" % (nm, freq)
    else:
        nm, pr, ad, cm = btn["name"], btn["protocol"], btn["address"], btn["command"]
        pulses, freq = encode_ir_protocol(pr, ad, cm)
        label = "%s (%s 0x%X:0x%X)" % (nm, pr, ad, cm)
    ok, err, ack = ir_send(pulses, cfg, carrier=freq)
    ack_txt = ("  ACK=" + ack.hex(" ")) if ack else ""
    message(scr, st, ctrl_name, ["Sent " + label + ack_txt if ok else ("TX Failed: " + str(err))])

def _ir_find_button_tui(scr, st, cfg, title, entries):
    """Send (ctrl_name, btn_obj) entries one by one until user presses a key to stop."""
    if not entries:
        message(scr, st, title, ["No buttons matched."])
        return
    paused, idx = False, 0
    scr.timeout(50)
    try:
        while idx < len(entries):
            cname, btn = entries[idx]
            bname = btn[0] if isinstance(btn, tuple) else btn.get("name", "BTN")
            if not paused:
                if isinstance(btn, tuple):
                    p, f = encode_ir_protocol(btn[1], btn[2], btn[3])
                elif btn.get("type") == "raw":
                    p, f = btn["data"], btn.get("carrier", 38000)
                else:
                    p, f = encode_ir_protocol(btn["protocol"], btn["address"], btn["command"])
                ir_send(p, cfg, carrier=f)
                idx += 1
            pct = int(idx * 100 / max(1, len(entries)))
            bar = "[" + ("#" * (pct // 5)) + ("." * (20 - pct // 5)) + "]"
            scr.erase()
            h, w = scr.getmaxyx()
            header(scr, st, title)
            if h >= 10 and w >= 30:
                draw_frame(scr, 1, h - 2, 1, w - 2)
            put(scr, 3, 3, "Remote: %s" % cname[:34], curses.A_BOLD)
            put(scr, 4, 3, "Button: %s" % bname[:34], curses.color_pair(2) | curses.A_BOLD)
            put(scr, 6, 3, "Prog:   %s %d/%d (%d%%)" % (bar, idx, len(entries), pct))
            put(scr, 8, 3, "State:  %s" % ("PAUSED" if paused else "AUTO-SENDING 1 BY 1"))
            put(scr, h - 1, 1, "Space/Enter=STOP & Found!  p=Pause  q=Cancel", curses.A_DIM)
            scr.refresh()
            t_end = time.monotonic() + (0.1 if paused else 0.45)
            while time.monotonic() < t_end:
                k = scr.getch()
                if k in (ord("q"), ord("x"), 27):
                    return
                if k == ord("p"):
                    paused = not paused
                    break
                if k in (ord(" "), 10, 13, ord("s")):
                    scr.timeout(-1)
                    if isinstance(btn, tuple):
                        p, f = encode_ir_protocol(btn[1], btn[2], btn[3])
                    elif btn.get("type") == "raw":
                        p, f = btn["data"], btn.get("carrier", 38000)
                    else:
                        p, f = encode_ir_protocol(btn["protocol"], btn["address"], btn["command"])
                    sname = re.sub(r"[^A-Za-z0-9_.-]+", "_", "%s_%s" % (cname, bname))[:38].strip("_") or "Found_IR"
                    save_signal(st, "ir", sname, p, {"remote": cname, "carrier_hz": f, "decoded": decode_ir(p, f)})
                    message(scr, st, "Working Button Found & Saved!", [
                        "Saved as: " + sname,
                        "  Remote: " + cname,
                        "  Button: " + bname,
                    ])
                    return
    finally:
        scr.timeout(-1)

def ir_controllers_screen(scr, st, cfg):
    rpos = 0
    while True:
        custom = list_custom_ir_controllers()
        all_ctrls = custom + IR_LIBRARY
        items = [
            (">>> Find Power On/Off (All Remotes) <<<", "Send ONLY Power/On/Off across all remotes 1 by 1", True),
            (">>> Find Working Button (Auto-Send) <<<", "Send buttons 1 by 1 across a category until one works", True),
        ]
        items += [(c["name"], "[%s] %s (%d btns)" % (c["cat"], c["proto"], len(c["buttons"])), True) for c in all_ctrls]
        items.append(("+ Import .ir File", "Load any Flipper Zero .ir remote into ~/.ikaros/ir_remotes/", True))
        r_idx = menu(scr, st, "IR Controllers", items, "Enter open remote   q back", start=rpos)
        if r_idx is None:
            return
        rpos = r_idx
        if r_idx == 0:
            entries = []
            for c in all_ctrls:
                for b in c["buttons"]:
                    bn = (b[0] if isinstance(b, tuple) else b.get("name", "")).lower()
                    if re.search(r"\b(power|pwr|on|off|standby)\b", bn):
                        entries.append((c["name"], b))
            _ir_find_button_tui(scr, st, cfg, "Find Power On/Off (All)", entries)
            continue
        if r_idx == 1:
            cats = sorted({c["cat"] for c in all_ctrls})
            c_pick = menu(scr, st, "Select Category to Test", [("All Categories", "%d remotes" % len(all_ctrls), True)] + [(cat, "All remotes in " + cat, True) for cat in cats])
            if c_pick is None:
                continue
            sel_ctrls = all_ctrls if c_pick == 0 else [c for c in all_ctrls if c["cat"] == cats[c_pick - 1]]
            f_pick = menu(scr, st, "Which Buttons?", [("All Buttons", "Send every button in order", True), ("Power Only", "Send only Power buttons", True), ("Custom Filter...", "Match button name (e.g. mute, vol, input)", True)])
            if f_pick is None:
                continue
            flt = ""
            if f_pick == 1:
                flt = "power"
            elif f_pick == 2:
                flt = (prompt(scr, "Button name contains: ", "") or "").lower()
            entries = []
            for c in sel_ctrls:
                for b in c["buttons"]:
                    bn = (b[0] if isinstance(b, tuple) else b.get("name", "")).lower()
                    if not flt or flt in bn:
                        entries.append((c["name"], b))
            _ir_find_button_tui(scr, st, cfg, "Find Working Button", entries)
            continue
        if r_idx == len(all_ctrls) + 2:
            ir_import_file_screen(scr, st)
            continue
        ctrl = all_ctrls[r_idx - 2]
        bpos = 0
        while True:
            b_items = [(">>> Auto-Send All Buttons 1 by 1 <<<", "Press Space/Enter when device reacts", True)]
            for b in ctrl["buttons"]:
                if isinstance(b, tuple):
                    b_items.append((b[0], "%s  0x%X : 0x%X" % (b[1], b[2], b[3]), True))
                elif b.get("type") == "raw":
                    b_items.append((b["name"], "RAW %d pulses @ %dHz" % (len(b["data"]), b.get("carrier", 38000)), True))
                else:
                    b_items.append((b["name"], "%s  0x%X : 0x%X" % (b["protocol"], b["address"], b["command"]), True))
            b_idx = menu(scr, st, ctrl["name"], b_items, "Enter transmit button   q back", start=bpos)
            if b_idx is None:
                break
            bpos = b_idx
            if b_idx == 0:
                _ir_find_button_tui(scr, st, cfg, ctrl["name"], [(ctrl["name"], b) for b in ctrl["buttons"]])
            else:
                _send_controller_button(scr, st, cfg, ctrl["name"], ctrl["buttons"][b_idx - 1])

def ir_import_file_screen(scr, st):
    candidates = []
    for base in (os.path.expanduser("~"), os.path.expanduser("~/Desktop"), os.path.expanduser("~/Downloads")):
        if os.path.isdir(base):
            for fn in sorted(os.listdir(base)):
                if fn.lower().endswith(".ir"):
                    candidates.append(os.path.join(base, fn))
    items = [(os.path.basename(p), os.path.dirname(p), True) for p in candidates]
    items.append(("Enter custom file path...", "Type full path to any .ir file", True))
    idx = menu(scr, st, "Import Flipper .ir File", items)
    if idx is None:
        return
    src = candidates[idx] if idx < len(candidates) else prompt(scr, "Path to .ir file: ")
    if not src or not os.path.isfile(os.path.expanduser(src)):
        message(scr, st, "Import .ir", ["File not found:", str(src)])
        return
    src = os.path.expanduser(src)
    try:
        parsed = parse_flipper_ir_file(src)
        if not parsed["buttons"]:
            message(scr, st, "Import .ir", ["No valid IR signals found in file."])
            return
        os.makedirs(IR_REMOTES_DIR, exist_ok=True)
        dst = os.path.join(IR_REMOTES_DIR, os.path.basename(src))
        shutil.copyfile(src, dst)
        message(scr, st, "Import .ir", ["Imported '%s' (%d buttons)!" % (parsed["name"], len(parsed["buttons"])),
                                       "Saved to: " + dst])
    except Exception as e:
        message(scr, st, "Import .ir", ["Failed to import:", str(e)])

def ir_ok():
    return ocru_available() or bool(which_cached("ir-ctl"))

IR_QE_LISTS = {
    "tv": [
        (0x04,0x08),(0x04,0x0B),(0x04,0x02),(0x04,0x01),(0x04,0x00),(0x04,0x10),(0x04,0x11),(0x04,0x12),
        (0x04,0x13),(0x04,0x14),(0x04,0x15),(0x04,0x16),(0x04,0x17),(0x04,0x18),(0x04,0x19),(0x04,0x1A),
        (0x04,0x1B),(0x04,0x1C),(0x04,0x1D),(0x04,0x1E),(0x04,0x1F),(0x04,0x20),(0x04,0x21),(0x04,0x22),
        (0x07,0x02),(0x07,0x01),(0x07,0x08),(0x07,0x22),(0x07,0x00),(0x07,0x10),(0x07,0x11),(0x07,0x12),
        (0x07,0x13),(0x07,0x14),(0x07,0x15),(0x07,0x16),(0x07,0x17),(0x07,0x18),(0x07,0x19),(0x07,0x1A),
        (0x10,0x02),(0x10,0x01),(0x10,0x08),(0x10,0x40),(0x10,0x00),(0x10,0x10),(0x10,0x11),(0x10,0x12),
        (0x10,0x13),(0x10,0x14),(0x10,0x15),(0x10,0x16),(0x10,0x17),(0x10,0x18),(0x10,0x19),(0x10,0x1A),
        (0x40,0x08),(0x40,0x0C),(0x40,0x02),(0x40,0x01),(0x40,0x00),(0x40,0x10),(0x40,0x11),(0x40,0x12),
        (0x40,0x13),(0x40,0x14),(0x40,0x15),(0x40,0x16),(0x40,0x17),(0x40,0x18),(0x40,0x19),(0x40,0x1A),
        (0x00,0x08),(0x00,0x02),(0x00,0x01),(0x00,0x40),(0x00,0x00),(0x00,0x10),(0x00,0x11),(0x00,0x12),
        (0x00,0x13),(0x00,0x14),(0x00,0x15),(0x00,0x16),(0x00,0x17),(0x00,0x18),(0x00,0x19),(0x00,0x1A),
        (0x20,0x02),(0x20,0x01),(0x20,0x08),(0x20,0x00),(0x20,0x10),(0x20,0x11),(0x20,0x40),(0x20,0x12),
        (0x20,0x13),(0x20,0x14),(0x20,0x15),(0x20,0x16),(0x20,0x17),(0x20,0x18),(0x20,0x19),(0x20,0x1A),
        (0x08,0x02),(0x08,0x01),(0x08,0x08),(0x08,0x00),(0x08,0x10),(0x08,0x40),(0x08,0x11),(0x08,0x12),
        (0x08,0x13),(0x08,0x14),(0x08,0x15),(0x08,0x16),(0x08,0x17),(0x08,0x18),(0x08,0x19),(0x08,0x1A),
        (0x01,0x08),(0x01,0x02),(0x01,0x01),(0x01,0x00),(0x01,0x10),(0x01,0x40),(0x01,0x11),(0x01,0x12),
        (0x01,0x13),(0x01,0x14),(0x01,0x15),(0x01,0x16),(0x01,0x17),(0x01,0x18),(0x01,0x19),(0x01,0x1A),
        (0xA8,0x08),(0xA8,0x02),(0xA8,0x01),(0xA8,0x00),(0xA8,0x10),(0xA8,0x11),(0xA8,0x12),(0xA8,0x40),
        (0xA8,0x13),(0xA8,0x14),(0xA8,0x15),(0xA8,0x16),(0xA8,0x17),(0xA8,0x18),(0xA8,0x19),(0xA8,0x1A),
        (0xE0,0x08),(0xE0,0x02),(0xE0,0x01),(0xE0,0x00),(0xE0,0x10),(0xE0,0x11),(0xE0,0x12),(0xE0,0x40),
        (0xE0,0x13),(0xE0,0x14),(0xE0,0x15),(0xE0,0x16),(0xE0,0x17),(0xE0,0x18),(0xE0,0x19),(0xE0,0x1A),
        (0x18,0x08),(0x18,0x02),(0x18,0x01),(0x18,0x00),(0x18,0x10),(0x18,0x11),(0x18,0x12),(0x18,0x40),
        (0x18,0x13),(0x18,0x14),(0x18,0x15),(0x18,0x16),(0x18,0x17),(0x18,0x18),(0x18,0x19),(0x18,0x1A),
        (0x50,0x08),(0x50,0x02),(0x50,0x01),(0x50,0x00),(0x50,0x10),(0x50,0x11),(0x50,0x12),(0x50,0x40),
        (0x50,0x13),(0x50,0x14),(0x50,0x15),(0x50,0x16),(0x50,0x17),(0x50,0x18),(0x50,0x19),(0x50,0x1A),
        (0x28,0x08),(0x28,0x02),(0x28,0x01),(0x28,0x00),(0x28,0x10),(0x28,0x11),(0x28,0x12),(0x28,0x40),
        (0x28,0x13),(0x28,0x14),(0x28,0x15),(0x28,0x16),(0x28,0x17),(0x28,0x18),(0x28,0x19),(0x28,0x1A),
        (0x30,0x08),(0x30,0x02),(0x30,0x01),(0x30,0x00),(0x30,0x10),(0x30,0x11),(0x30,0x12),(0x30,0x40),
        (0x30,0x13),(0x30,0x14),(0x30,0x15),(0x30,0x16),(0x30,0x17),(0x30,0x18),(0x30,0x19),(0x30,0x1A),
        (0x58,0x08),(0x58,0x02),(0x58,0x01),(0x58,0x00),(0x58,0x10),(0x58,0x11),(0x58,0x12),(0x58,0x40),
        (0x60,0x08),(0x60,0x02),(0x60,0x01),(0x60,0x00),(0x60,0x10),(0x60,0x11),(0x60,0x12),(0x60,0x40),
    ],
    "led": [
        (0x00,x) for x in range(0x20)] + [(0xFF,x) for x in range(0x18)] + [
        (0xEF,x) for x in range(0x10)] + [(0x44,x) for x in range(0x10)] + [(0x74,x) for x in range(0x10)
    ],
    "toy": [
        (0x00,0x01),(0x00,0x02),(0x00,0x04),(0x00,0x08),(0x00,0x10),(0x00,0x20),(0x00,0x40),(0x00,0x80),
        (0x00,0x03),(0x00,0x05),(0x00,0x06),(0x00,0x09),(0x00,0x0A),(0x00,0x0C),(0x00,0x11),(0x00,0x12),
        (0x00,0x18),(0x00,0x24),(0x00,0x30),(0x00,0x48),(0x00,0x60),(0x00,0x90),(0x00,0xC0),(0x00,0xFF),
        (0x01,0x01),(0x01,0x02),(0x01,0x04),(0x01,0x08),(0x01,0x10),(0x01,0x20),(0x01,0x40),(0x01,0x80),
        (0x01,0x03),(0x01,0x05),(0x01,0x06),(0x01,0x09),(0x01,0x0A),(0x01,0x0C),(0x01,0x11),(0x01,0x12),
        (0x02,0x01),(0x02,0x02),(0x02,0x04),(0x02,0x08),(0x02,0x10),(0x02,0x20),(0x02,0x40),(0x02,0x80),
        (0x02,0x03),(0x02,0x05),(0x02,0x06),(0x02,0x09),(0x02,0x0A),(0x02,0x0C),(0x02,0x11),(0x02,0x12),
        (0x03,0x01),(0x03,0x02),(0x03,0x04),(0x03,0x08),(0x03,0x10),(0x03,0x20),(0x03,0x40),(0x03,0x80),
        (0x04,0x01),(0x04,0x02),(0x04,0x04),(0x04,0x08),(0x04,0x10),(0x04,0x20),(0x04,0x40),(0x04,0x80),
        (0xAA,0x01),(0xAA,0x02),(0xAA,0x03),(0xAA,0x04),(0xAA,0x05),(0xAA,0x06),(0xAA,0x08),(0xAA,0x10),
        (0xAA,0x20),(0xAA,0x40),(0xAA,0x80),(0xAA,0x11),(0xAA,0x22),(0xAA,0x44),(0xAA,0x88),(0xAA,0xFF),
        (0x55,0x01),(0x55,0x02),(0x55,0x03),(0x55,0x04),(0x55,0x05),(0x55,0x06),(0x55,0x08),(0x55,0x10),
        (0x55,0x20),(0x55,0x40),(0x55,0x80),(0x55,0x11),(0x55,0x22),(0x55,0x44),(0x55,0x88),(0x55,0xFF),
        (0xFE,0x01),(0xFE,0x02),(0xFE,0x04),(0xFE,0x08),(0xFE,0x10),(0xFE,0x20),(0xFE,0x40),(0xFE,0x80),
    ],
    "rc": [
        (a, c) for a in (0x00, 0x08, 0x10) for c in (1,2,3,4,5,6,7,8,9,0xA,0xB,0xC,0x10,0x20,0x40,0x80)
    ] + [
        (a, c) for a in (0x18, 0x88, 0xCC, 0x90, 0x98, 0xA0) for c in range(1, 9)
    ],
    "stream": [
        (0x01,0x15),(0x01,0x14),(0x01,0x12),(0x01,0x13),(0x01,0x16),(0x01,0x17),(0x01,0x0D),(0x01,0x0E),
        (0x01,0x0F),(0x01,0x10),(0x01,0x11),(0x01,0x00),(0x01,0x01),(0x01,0x02),(0x01,0x03),(0x01,0x04),
        (0x01,0x05),(0x01,0x06),(0x01,0x07),(0x01,0x08),(0x01,0x09),(0x01,0x0A),(0x01,0x0B),(0x01,0x0C),
        (0x01,0x18),(0x01,0x19),(0x01,0x1A),(0x01,0x1B),(0x01,0x1C),(0x01,0x1D),(0x01,0x1E),(0x01,0x1F),
        (0x00,0x15),(0x00,0x14),(0x00,0x12),(0x00,0x13),(0x00,0x16),(0x00,0x17),(0x00,0x0D),(0x00,0x0E),
        (0x11,0x15),(0x11,0x14),(0x11,0x12),(0x11,0x13),(0x11,0x16),(0x11,0x17),(0x11,0x0D),(0x11,0x0E),
        (0x04,0x15),(0x04,0x14),(0x04,0x12),(0x04,0x13),(0x04,0x16),(0x04,0x17),(0x04,0x0D),(0x04,0x0E),
        (0x04,0x0F),(0x04,0x10),(0x04,0x1B),(0x04,0x1C),(0x04,0x1D),(0x04,0x1E),(0x04,0x1F),(0x04,0x20),
        (0x05,0x15),(0x05,0x14),(0x05,0x12),(0x05,0x13),(0x05,0x16),(0x05,0x17),(0x05,0x0D),(0x05,0x0E),
        (0x40,0x15),(0x40,0x14),(0x40,0x12),(0x40,0x13),(0x40,0x16),(0x40,0x17),(0x40,0x0D),(0x40,0x0E),
        (0x77,0x15),(0x77,0x14),(0x77,0x12),(0x77,0x13),(0x77,0x16),(0x77,0x17),(0x77,0x0D),(0x77,0x0E),
        (0x77,0x00),(0x77,0x01),(0x77,0x02),(0x77,0x03),(0x77,0x04),(0x77,0x05),(0x77,0x06),(0x77,0x07),
        (0x87,0x15),(0x87,0x14),(0x87,0x12),(0x87,0x13),(0x87,0x16),(0x87,0x17),(0x87,0x0D),(0x87,0x0E),
        (0x0F,0x15),(0x0F,0x14),(0x0F,0x12),(0x0F,0x13),(0x0F,0x16),(0x0F,0x17),(0x0F,0x0D),(0x0F,0x0E),
        (0x02,0x15),(0x02,0x14),(0x02,0x12),(0x02,0x13),(0x02,0x16),(0x02,0x17),(0x02,0x0D),(0x02,0x0E),
        (0x02,0x00),(0x02,0x01),(0x02,0x02),(0x02,0x03),(0x02,0x04),(0x02,0x05),(0x02,0x06),(0x02,0x07),
        (0x03,0x15),(0x03,0x14),(0x03,0x12),(0x03,0x13),(0x03,0x16),(0x03,0x17),(0x03,0x0D),(0x03,0x0E),
        (0x06,0x15),(0x06,0x14),(0x06,0x12),(0x06,0x13),(0x06,0x16),(0x06,0x17),(0x06,0x0D),(0x06,0x0E),
    ],
    "projector": [
        (a, c) for a in (0x83, 0x30, 0x4E, 0x32, 0x00, 0x04) for c in (0x08, 0x12, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x40, 0x90)
    ],
    "audio": [
        (a, c) for a in (0x7A, 0x7E, 0x10, 0x20, 0x50, 0x85) for c in (0x08, 0x0A, 0x0B, 0x0C, 0x0F, 0x10, 0x11, 0x12, 0x1A, 0x1B, 0x1E, 0x1F)
    ],
    "ac_fan": [
        (a, c) for a in (0x80, 0x88, 0x02, 0x12, 0x48, 0xB2) for c in range(0x00, 0x20)
    ],
    "boards": [
        (0x04, c) for c in (0x08, 0x0B, 0x09, 0x10, 0x11, 0x40, 0x41, 0x43, 0x44, 0x4B, 0x5B, 0x28, 0x02, 0x03)
    ] + [
        (0x07, c) for c in (0x02, 0x07, 0x0B, 0x0F, 0x10, 0x11, 0x12, 0x1A, 0x2D, 0x60, 0x62, 0x65, 0x68)
    ],
    "dslr": [
        (a, c) for a in (0x00, 0x10, 0xB4, 0xB9) for c in (0x01, 0x02, 0x03, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0xB4, 0xB5)
    ],
}
IR_QE_DEFAULT_NAMES = [
    ("tv", "TV / Displays"),
    ("led", "LED Strips"),
    ("toy", "Toys"),
    ("rc", "RC Cars / Drones"),
    ("stream", "Streaming Boxes"),
    ("projector", "Projectors (Epson/BenQ)"),
    ("audio", "Soundbars & Audio"),
    ("ac_fan", "AC / Fans / Heaters"),
    ("boards", "Interactive Boards"),
    ("dslr", "DSLR Camera Shutters"),
    ("full", "Full Sweep (65,536)"),
    ("custom", "Custom Address (0x00..0xFF)"),
]
IR_QE_CFG_FILE = os.path.join(HOME, "ir_qe_config.json")
_IR_QE = {"running": False, "mode": "tv", "proto": "NEC", "idx": 0, "total": 0, "addr": 0, "cmd": 0, "hits": [], "lock": threading.Lock()}

def _load_ir_qe_cfg():
    try:
        with open(IR_QE_CFG_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                return {"names": d.get("names", {}), "custom": d.get("custom", {})}
    except Exception:
        pass
    return {"names": {}, "custom": {}}

def _save_ir_qe_cfg(cfg):
    os.makedirs(HOME, exist_ok=True)
    with open(IR_QE_CFG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

def _ir_qe_categories():
    cfg = _load_ir_qe_cfg()
    names = cfg.get("names", {})
    out = []
    for cid, dname in IR_QE_DEFAULT_NAMES:
        cnt = 65536 if cid == "full" else (256 if cid == "custom" else len(IR_QE_LISTS.get(cid, [])))
        out.append({"id": cid, "name": names.get(cid, dname), "count": cnt, "custom": False})
    for cid, cdata in cfg.get("custom", {}).items():
        pairs = cdata.get("pairs", [])
        out.append({"id": cid, "name": names.get(cid, cdata.get("name", cid)), "count": len(pairs), "custom": True})
    return out

def _ir_qe_save_hit(st, proto, addr, cmd):
    d = os.path.join(profile_dir(st["profile"]), "loot", "ir")
    os.makedirs(d, exist_ok=True)
    log_p = os.path.join(d, "ir_hits.txt")
    with open(log_p, "a", encoding="utf-8") as f:
        f.write("proto=%s addr=0x%02X cmd=0x%02X\n" % (proto, addr, cmd))
    p, freq = encode_ir_protocol(proto, addr, cmd)
    name = "QE_%s_%02X_%02X" % (proto, addr, cmd)
    save_signal(st, "ir", name, p, {"remote": "IR_Sweep_QE", "carrier_hz": freq,
                                    "decoded": {"protocol": proto, "address": addr, "command": cmd}})
    return log_p

def _ir_qe_pairs(mode, custom_addr=0):
    if mode == "custom":
        return [(custom_addr & 0xFF, c) for c in range(256)]
    if mode == "full":
        return [(a, c) for a in range(256) for c in range(256)]
    cfg = _load_ir_qe_cfg()
    if mode in cfg.get("custom", {}):
        return [(int(a) & 0xFF, int(c) & 0xFF) for a, c in cfg["custom"][mode].get("pairs", [])]
    return IR_QE_LISTS.get(mode, IR_QE_LISTS["tv"])

def _ir_qe_worker(st, cfg, mode, proto, custom_addr=0, delay_ms=300):
    pairs = _ir_qe_pairs(mode, custom_addr)
    delay_s = max(0.05, min(2.0, int(delay_ms or 300) / 1000.0))
    with _IR_QE["lock"]:
        _IR_QE.update(running=True, mode=mode, proto=proto, idx=0, total=len(pairs), addr=0, cmd=0)
    for idx, (addr, cmd) in enumerate(pairs):
        if not _IR_QE["running"]:
            break
        with _IR_QE["lock"]:
            _IR_QE.update(idx=idx + 1, addr=addr, cmd=cmd)
        p, f = encode_ir_protocol(proto, addr, cmd)
        ir_send(p, cfg, carrier=f)
        time.sleep(delay_s)
    with _IR_QE["lock"]:
        _IR_QE["running"] = False

def ir_qe_screen(scr, st, cfg):
    while True:
        cats = _ir_qe_categories()
        items = [(c["name"], "%d codes%s" % (c["count"], " [custom]" if c["custom"] else ""), True) for c in cats]
        items += [
            ("Rename Any Category",      "Save custom category name permanently", True),
            ("+ Add Custom Category",    "Create & save your own IR sweep list", True),
            ("Reset Category Names",     "Restore default category names", True),
        ]
        m_idx = menu(scr, st, "IR Sweep QE (Persistent)", items)
        if m_idx is None:
            return
        if m_idx == len(cats):
            pick = menu(scr, st, "Pick Category to Rename", [(c["name"], c["id"], True) for c in cats])
            if pick is not None:
                nn = prompt(scr, "New name for '%s': " % cats[pick]["name"], cats[pick]["name"])
                if nn and nn.strip():
                    qcfg = _load_ir_qe_cfg()
                    qcfg["names"][cats[pick]["id"]] = nn.strip()
                    _save_ir_qe_cfg(qcfg)
                    message(scr, st, "Saved", ["Renamed to '%s' (persisted)." % nn.strip()])
            continue
        if m_idx == len(cats) + 1:
            cname = prompt(scr, "New category name: ", "")
            raw_p = prompt(scr, "Hex pairs (e.g. 04:08, 04:0B, 07:02): ", "04:08, 04:0B")
            if cname and raw_p:
                pairs = []
                for tok in raw_p.replace(";", ",").split(","):
                    if ":" in tok:
                        try:
                            a, c = tok.strip().split(":", 1)
                            pairs.append([int(a, 16) & 0xFF, int(c, 16) & 0xFF])
                        except ValueError:
                            pass
                if pairs:
                    cid = "c_" + re.sub(r"[^a-z0-9_]+", "_", cname.lower()).strip("_")
                    qcfg = _load_ir_qe_cfg()
                    qcfg["custom"][cid] = {"name": cname.strip(), "pairs": pairs}
                    _save_ir_qe_cfg(qcfg)
                    message(scr, st, "Saved", ["Saved '%s' (%d codes) permanently!" % (cname.strip(), len(pairs))])
            continue
        if m_idx == len(cats) + 2:
            if confirm(scr, "Reset category names to defaults?"):
                qcfg = _load_ir_qe_cfg()
                qcfg["names"] = {}
                _save_ir_qe_cfg(qcfg)
            continue
        break
    mode = cats[m_idx]["id"]
    protos = ["NEC", "Samsung", "RC5", "Sony12"]
    p_idx = menu(scr, st, "Select IR Protocol", [(p, "IR protocol", True) for p in protos])
    if p_idx is None:
        return
    proto = protos[p_idx]
    c_addr = 0
    if mode == "custom":
        s = prompt(scr, "Address hex (e.g. 0x04): ", "0x04")
        if s is None:
            return
        try:
            c_addr = int(s, 16) if s.lower().startswith("0x") else int(s)
        except ValueError:
            c_addr = 0
    pairs = _ir_qe_pairs(mode, c_addr)
    paused, idx, hits = False, 0, 0
    scr.timeout(50)
    try:
        while idx < len(pairs):
            addr, cmd = pairs[idx]
            if not paused:
                p, f = encode_ir_protocol(proto, addr, cmd)
                ir_send(p, cfg, carrier=f)
                idx += 1
            pct = int(idx * 100 / max(1, len(pairs)))
            bar = "[" + ("#" * (pct // 5)) + ("." * (20 - pct // 5)) + "]"
            scr.erase()
            h, w = scr.getmaxyx()
            header(scr, st, "IR Sweep QE: " + mode.upper())
            if h >= 10 and w >= 30:
                draw_frame(scr, 1, h - 2, 1, w - 2)
            put(scr, 3, 3, "Proto: %-8s  Addr: 0x%02X  Cmd: 0x%02X" % (proto, addr, cmd), curses.A_BOLD)
            put(scr, 5, 3, "Prog:  %s %d/%d (%d%%)" % (bar, idx, len(pairs), pct))
            put(scr, 7, 3, "State: %s   | Hits saved: %d" % ("PAUSED" if paused else "RUNNING", hits), curses.color_pair(1 if paused else 2) | curses.A_BOLD)
            put(scr, h - 1, 1, "Space=Pause/Resume  s=Save Hit  q=Stop", curses.A_DIM)
            scr.refresh()
            t_end = time.monotonic() + (0.1 if paused else 0.35)
            stop = False
            while time.monotonic() < t_end:
                k = scr.getch()
                if k in (ord("q"), ord("x"), 27):
                    stop = True
                    break
                if k in (ord(" "), ord("p")):
                    paused = not paused
                    break
                if k == ord("s"):
                    _ir_qe_save_hit(st, proto, addr, cmd)
                    hits += 1
                    break
            if stop:
                break
    finally:
        scr.timeout(-1)

IRDB_DIR = os.path.join(HOME, "irdb")

def _irdb_categories():
    if not os.path.isdir(IRDB_DIR):
        return []
    out = []
    for d in sorted(os.listdir(IRDB_DIR)):
        if d.startswith(".") or not os.path.isdir(os.path.join(IRDB_DIR, d)):
            continue
        out.append(d)
    return out

def _irdb_files(cat, q="", limit=250):
    base = os.path.join(IRDB_DIR, os.path.basename(cat))
    if not os.path.isdir(base):
        return []
    ql = str(q or "").strip().lower()
    out = []
    for root, _, files in sorted(os.walk(base)):
        for fn in sorted(files):
            if not fn.lower().endswith(".ir"):
                continue
            rel = os.path.relpath(os.path.join(root, fn), IRDB_DIR).replace("\\", "/")
            if ql and ql not in rel.lower():
                continue
            out.append({"rel": rel, "label": rel.split("/", 1)[-1][:-3].replace("/", " / ")})
            if len(out) >= limit:
                return out
    return out

def _irdb_safe_path(rel):
    p = os.path.abspath(os.path.join(IRDB_DIR, str(rel).lstrip("/\\")))
    if not p.startswith(os.path.abspath(IRDB_DIR) + os.sep) or not os.path.isfile(p):
        return None
    return p

def _irdb_power_entries(cat, q="", limit=200):
    entries = []
    for f in _irdb_files(cat, q, limit=120):
        fp = _irdb_safe_path(f["rel"])
        if not fp:
            continue
        try:
            c = parse_flipper_ir_file(fp)
            for b in c["buttons"]:
                bn = b.get("name", "") if isinstance(b, dict) else b[0]
                if re.search(r"\b(power|pwr|on|off|standby|cool|heat|stop)\b", bn, re.IGNORECASE):
                    entries.append((f["label"], b))
                    if len(entries) >= limit:
                        return entries
        except Exception:
            continue
    return entries

def ir_irdb_screen(scr, st, cfg):
    cats = _irdb_categories()
    if not cats:
        message(scr, st, "Massive IRDB", ["IRDB not found at:", IRDB_DIR])
        return
    cpos = 0
    while True:
        c_idx = menu(scr, st, "Massive IRDB (%d Categories)" % len(cats),
                     [(c, "Browse brands or Find Power On/Off", True) for c in cats], start=cpos)
        if c_idx is None:
            return
        cpos = c_idx
        cat = cats[c_idx]
        act = menu(scr, st, "IRDB > " + cat, [
            ("Find Power On/Off Across " + cat, "Auto-send Power/On/Off 1 by 1 until stopped", True),
            ("Browse All Brands / Models",      "Pick any .ir file in " + cat, True),
            ("Search Brand / Model...",         "Filter .ir files by name", True),
        ])
        if act is None:
            continue
        if act == 0:
            entries = _irdb_power_entries(cat)
            _ir_find_button_tui(scr, st, cfg, "IRDB Power: " + cat, entries)
            continue
        q = prompt(scr, "Search %s (blank=all): " % cat, "") if act == 2 else ""
        if act == 2 and q is None:
            continue
        files = _irdb_files(cat, q or "", limit=300)
        if not files:
            message(scr, st, cat, ["No matching .ir files."])
            continue
        f_idx = menu(scr, st, "%s (%d files)" % (cat, len(files)), [(f["label"], f["rel"], True) for f in files])
        if f_idx is None:
            continue
        fp = _irdb_safe_path(files[f_idx]["rel"])
        if not fp:
            continue
        ctrl = parse_flipper_ir_file(fp)
        bpos = 0
        while True:
            b_items = [(">>> Auto-Send All Buttons 1 by 1 <<<", "Press Space/Enter when device reacts", True),
                       ("+ Import to My Controllers", "Copy to ~/.ikaros/ir_remotes/", True)]
            for b in ctrl["buttons"]:
                desc = ("RAW %dp" % len(b["data"])) if b.get("type") == "raw" else ("%s 0x%X:0x%X" % (b["protocol"], b["address"], b["command"]))
                b_items.append((b["name"], desc, True))
            bi = menu(scr, st, files[f_idx]["label"][:36], b_items, start=bpos)
            if bi is None:
                break
            bpos = bi
            if bi == 0:
                _ir_find_button_tui(scr, st, cfg, files[f_idx]["label"], [(files[f_idx]["label"], b) for b in ctrl["buttons"]])
            elif bi == 1:
                os.makedirs(IR_REMOTES_DIR, exist_ok=True)
                dst = os.path.join(IR_REMOTES_DIR, os.path.basename(fp))
                shutil.copyfile(fp, dst)
                message(scr, st, "Imported", ["Copied to:", dst])
            else:
                _send_controller_button(scr, st, cfg, files[f_idx]["label"], ctrl["buttons"][bi - 2])

def ir_screen(scr, st):
    pos = 0
    while True:
        cfg = radio_cfg(st)
        backend = active_ir_backend(cfg)
        available = ir_ok()
        sigs = list_signals(st, "ir")
        custom_cnt = len(list_custom_ir_controllers())
        items = [
            ("Record IR Signal",     "Capture & auto-decode via " + backend.upper() if available else "No IR hardware", available),
            ("IR Controllers",       "%d built-in + %d custom .ir (incl. LG CreateBoard)" % (len(IR_LIBRARY), custom_cnt), available),
            ("Massive IRDB (All Brands)", "%d categories (ACs, TVs, Projectors, Audio...)" % len(_irdb_categories()), available and bool(_irdb_categories())),
            ("Saved IR Codes",       "%d recorded buttons - replay or delete" % len(sigs), True),
            ("TV / Board Power Blast","Sweep %d power codes (LG CreateBoard, TVs, Proj)" % len(UNIVERSAL_POWER_CODES), available),
            ("IR Sweep QE (TV/LED/RC)", "Flipper QE Universal Sweep: TV, LED, Toy, RC, Stream", available),
            ("Arduino-IR Builder",   "Encode custom Protocol + Addr + Cmd", available),
            ("Import .ir Controller","Add Flipper Zero .ir files from disk", True),
            ("Test IR LED (Blink)",  "Send 3x 38kHz bursts & confirm HW ACK", available),
            ("IR Hardware Status",   "backend=%s  ocru=%s  lirc=%d" % (backend, "yes" if ocru_available() else "no", len(lirc_devices())), True),
        ]
        i = menu(scr, st, "Infrared", items, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            if not available:
                message(scr, st, "Infrared", ["No IR hardware detected."])
                continue
            pulses, err = ir_record_live(scr, st, cfg, timeout=20)
            if err:
                message(scr, st, "Infrared", ["Capture failed:", err])
                continue
            dec = decode_ir(pulses, cfg["ir_carrier"])
            lines = ["Signal captured! (%d pulses)" % len(pulses), "",
                     "Protocol: %s" % dec.get("protocol", "RAW"),
                     "Carrier:  %d Hz" % dec.get("carrier_hz", 38000)]
            if dec.get("address") is not None:
                lines += ["Address:  0x%X" % dec["address"], "Command:  0x%X" % dec["command"]]
            lines += ["", "Arduino-IRremote:", "  " + dec.get("arduino_code", "")]
            message(scr, st, "IR Signal Captured", lines)
            if confirm(scr, "Test replay this signal now?"):
                ok, terr, ack = ir_send(pulses, cfg, carrier=dec.get("carrier_hz", 38000))
                message(scr, st, "Test Replay", [("Sent! ACK=" + ack.hex(" ")) if ok else ("Failed: " + str(terr))])
            name = prompt(scr, "Save button as (blank to skip): ")
            if name:
                rem = prompt(scr, "Remote group: ", "My_Remote") or "My_Remote"
                ok, e = save_signal(st, "ir", name, pulses, {"remote": rem, "carrier_hz": dec.get("carrier_hz", 38000), "decoded": dec})
                message(scr, st, "Infrared", ["Saved '%s' in %s." % (name, rem)] if ok else ["Could not save:", e])
        elif i == 1:
            ir_controllers_screen(scr, st, cfg)
        elif i == 2:
            ir_irdb_screen(scr, st, cfg)
        elif i == 3:
            if not sigs:
                message(scr, st, "Saved IR Codes", ["Nothing recorded yet. Use 'Record IR Signal' first."])
                continue
            spos = 0
            while True:
                sigs = list_signals(st, "ir")
                if not sigs:
                    break
                j = menu(scr, st, "Saved IR Codes", [(s["name"], "[%s] %s (%dp)" % (s.get("remote", "General"), (s.get("decoded") or {}).get("protocol", "RAW"), len(s.get("data", []))), True) for s in sigs], start=spos)
                if j is None:
                    break
                spos = j
                s = sigs[j]
                act = menu(scr, st, "IR > " + s["name"], [
                    ("Replay (1x)", "Send once", available), ("Replay (3x)", "Send 3 bursts", available),
                    ("Inspect / Arduino", "Show protocol & C++ snippet", True), ("Delete", "Remove button", True),
                ])
                if act in (0, 1):
                    ok, err, ack = ir_send(s["data"], cfg, carrier=s.get("carrier_hz", 38000), repeats=(1 if act == 0 else 3))
                    message(scr, st, s["name"], [("Sent! ACK=" + ack.hex(" ")) if ok else ("Failed: " + str(err))])
                elif act == 2:
                    d = s.get("decoded") or decode_ir(s["data"], s.get("carrier_hz", 38000))
                    info = ["Name: " + s["name"], "Remote: " + s.get("remote", "General"),
                            "Protocol: " + str(d.get("protocol", "RAW")), "Carrier: %d Hz" % s.get("carrier_hz", 38000),
                            "Pulses: %d" % len(s.get("data", [])), "", d.get("arduino_code", "")]
                    message(scr, st, "IR Info", info)
                elif act == 3 and confirm(scr, "Delete '%s'?" % s["name"]):
                    delete_signal(st, s["name"])
        elif i == 4:
            if not confirm(scr, "Blast %d power codes?" % len(UNIVERSAL_POWER_CODES)):
                continue
            sent = []
            for label, pr, ad, cm in UNIVERSAL_POWER_CODES:
                scr.erase()
                header(scr, st, "Power Blast")
                put(scr, 4, 4, "Sending: %s (%s 0x%X:0x%X)..." % (label, pr, ad, cm), curses.A_BOLD)
                scr.refresh()
                pulses, freq = encode_ir_protocol(pr, ad, cm)
                ok, _, _ = ir_send(pulses, cfg, carrier=freq)
                if ok:
                    sent.append(label)
                time.sleep(0.14)
            message(scr, st, "Power Blast", ["Sent %d / %d power codes:" % (len(sent), len(UNIVERSAL_POWER_CODES)), ", ".join(sent)])
        elif i == 5:
            ir_qe_screen(scr, st, cfg)
        elif i == 6:
            protos = list(IR_PROTOCOLS.keys())
            p_idx = menu(scr, st, "Select Protocol", [(p, IR_PROTOCOLS[p]["desc"], True) for p in protos])
            if p_idx is None:
                continue
            proto = protos[p_idx]
            a_s = prompt(scr, "Address (hex, e.g. 0x04): ", "0x04")
            c_s = prompt(scr, "Command (hex, e.g. 0x08): ", "0x08")
            if not a_s or not c_s:
                continue
            try:
                addr, cmd = int(a_s, 16), int(c_s, 16)
                pulses, freq = encode_ir_protocol(proto, addr, cmd)
            except Exception as e:
                message(scr, st, "Builder Error", [str(e)])
                continue
            ok, err, ack = ir_send(pulses, cfg, carrier=freq)
            message(scr, st, "Arduino-IR Builder", [
                ("Sent %s 0x%X:0x%X! ACK=%s" % (proto, addr, cmd, ack.hex(" "))) if ok else ("TX Failed: " + str(err)),
                "", arduino_snippet(proto, addr, cmd)
            ])
            name = prompt(scr, "Save as (blank to skip): ")
            if name:
                save_signal(st, "ir", name, pulses, {"remote": "Custom_IR", "carrier_hz": freq,
                                                     "decoded": {"protocol": proto, "address": addr, "command": cmd, "carrier_hz": freq,
                                                                 "arduino_code": arduino_snippet(proto, addr, cmd)}})
        elif i == 7:
            ir_import_file_screen(scr, st)
        elif i == 8:
            pulses, freq = encode_ir_protocol("NEC", 0x04, 0x08)
            ok, err, ack = ir_send(pulses, cfg, carrier=freq, repeats=3)
            message(scr, st, "Test IR LED", [
                "Status: " + ("OK - 3x 38kHz NEC bursts sent!" if ok else "FAILED: " + str(err)),
                "HW ACK: " + (ack.hex(" ") if ack else "(none)"),
                "Watch the green LED on your ELKSMART IR module!"
            ])
        else:
            ocru_available(force=True)
            message(scr, st, "IR Hardware Status", [
                "Active backend: " + backend.upper(),
                "ELKSMART USB:   " + ("CONNECTED (" + (_OCRU.variant or "D552") + ")" if ocru_available() else "not detected"),
                "LIRC devices:   " + (", ".join(lirc_devices()) or "none"),
                "Custom .ir dir: " + IR_REMOTES_DIR,
            ])


# ---------- 2. WI-FI / AIRODUMP EASY TARGET PICKER ----------
def _iface_driver(name):
    try:
        return os.path.basename(os.path.realpath("/sys/class/net/%s/device/driver" % name))
    except OSError:
        return "unknown"

def _iface_arphrd(name):
    try:
        return int(open("/sys/class/net/%s/type" % name).read().strip())
    except (OSError, ValueError):
        return 1

def list_wifi_ifaces():
    out = []
    try:
        txt = subprocess.run(["iw", "dev"], capture_output=True, text=True, timeout=4).stdout
        cur = None
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("Unnamed/non-netdev"):
                cur = None
            elif s.startswith("Interface "):
                nm = s.split()[1]
                drv = _iface_driver(nm)
                cur = {"name": nm, "type": "unknown", "ch": "-", "driver": drv,
                       "arphrd": _iface_arphrd(nm), "mon_ok": drv != "brcmfmac"}
                out.append(cur)
            elif cur and s.startswith("type "):
                cur["type"] = s.split()[1]
            elif cur and s.startswith("channel "):
                cur["ch"] = s.split()[1]
    except Exception:
        pass
    return out

def wifi_pick_iface(scr, st, prefer_monitor=False):
    ifs = list_wifi_ifaces()
    if not ifs:
        message(scr, st, "Wi-Fi", ["No wireless interfaces found (iw dev)."])
        return None
    if prefer_monitor:
        ifs.sort(key=lambda x: (0 if x["arphrd"] == 803 else (1 if x["mon_ok"] else 2)))
    else:
        ifs.sort(key=lambda x: (0 if x["mon_ok"] else 1))
    items = []
    for f in ifs:
        badge = "MONITOR READY" if f["mon_ok"] else "NO MONITOR (Pi built-in)"
        if f["arphrd"] == 803:
            badge = "MONITOR ACTIVE (803)"
        items.append((f["name"], "[%s] mode=%s ch=%s | %s" % (f["driver"], f["type"], f["ch"], badge), f["mon_ok"]))
    idx = menu(scr, st, "Select Wi-Fi Interface", items)
    return ifs[idx] if idx is not None else None

def wifi_toggle_monitor(scr, st, iface_name, enable=True):
    drv = _iface_driver(iface_name)
    if enable and drv == "brcmfmac":
        message(scr, st, "Unsupported Adapter", [
            "%s uses the Pi built-in 'brcmfmac' driver, which does NOT" % iface_name,
            "support airodump-ng monitor mode (ARPHRD stays Ethernet).",
            "",
            "Select your USB TP-Link Archer T2U Plus (rtl88XXau) instead!",
            "Tip: Reboot once so Pi built-in stays wlan0 (hotspot) and USB is wlan1."
        ])
        return False
    if enable:
        cur_if = next((f for f in list_wifi_ifaces() if f["name"] == iface_name), None)
        if cur_if and cur_if["type"] == "AP":
            if not confirm(scr, "WARNING: %s is running your Hotspot (AP)! Reboot first or stop AP?" % iface_name):
                return False
    pre = sudo_prefix()
    if enable:
        cmds = [
            pre + ["nmcli", "dev", "disconnect", iface_name],
            pre + ["nmcli", "dev", "set", iface_name, "managed", "no"],
            pre + ["ip", "link", "set", iface_name, "down"],
            pre + ["iw", "dev", iface_name, "set", "type", "monitor"],
            pre + ["ip", "link", "set", iface_name, "up"],
        ]
    else:
        cmds = [
            pre + ["ip", "link", "set", iface_name, "down"],
            pre + ["iw", "dev", iface_name, "set", "type", "managed"],
            pre + ["ip", "link", "set", iface_name, "up"],
            pre + ["nmcli", "dev", "set", iface_name, "managed", "yes"],
        ]
    for c in cmds:
        try:
            subprocess.run(c, capture_output=True, text=True, timeout=6)
        except Exception:
            pass
    if enable:
        arphrd = _iface_arphrd(iface_name)
        if arphrd != 803:
            # Fallback via iwconfig for Realtek WEXT drivers
            subprocess.run(pre + ["ip", "link", "set", iface_name, "down"], capture_output=True)
            subprocess.run(pre + ["iwconfig", iface_name, "mode", "monitor"], capture_output=True)
            subprocess.run(pre + ["ip", "link", "set", iface_name, "up"], capture_output=True)
            arphrd = _iface_arphrd(iface_name)
        if arphrd == 803:
            message(scr, st, "Wi-Fi Mode", ["%s (%s) is now in MONITOR mode (ARPHRD=803)!" % (iface_name, drv)])
            return True
        message(scr, st, "Wi-Fi Mode", ["Could not switch %s to monitor mode (ARPHRD=%d)." % (iface_name, arphrd)])
        return False
    message(scr, st, "Wi-Fi Mode", ["%s restored to MANAGED mode." % iface_name])
    return True

# Session clipboard shared between Wi-Fi scan & Command Builder
CLIPBOARD = {"mac": "", "ch": "", "essid": "", "iface": ""}

def _copy_to_sys_clip(text):
    for clip_cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if which_cached(clip_cmd[0]):
            try:
                env = {**os.environ, "DISPLAY": _detect_x_display()}
                subprocess.run(clip_cmd, input=text, text=True, env=env, timeout=2)
                return True
            except Exception:
                pass
    return False

def parse_airodump_csv(csv_path):
    """Parse both APs and connected/probing Clients from an airodump-ng CSV file."""
    aps, clients = [], []
    if not os.path.isfile(csv_path):
        return aps, clients
    ap_map = {}
    section = "ap"
    try:
        with open(csv_path, encoding="utf-8", errors="replace") as f:
            for row in csv.reader(f):
                if not row:
                    continue
                first = row[0].strip()
                if first == "BSSID":
                    section = "ap"
                    continue
                if first == "Station MAC":
                    section = "sta"
                    continue
                if section == "ap" and len(row) >= 14 and len(first) == 17 and first.count(":") == 5:
                    ch, enc, pwr = row[3].strip(), row[5].strip(), row[8].strip()
                    essid = row[13].strip() or "<hidden>"
                    try:
                        pwr_i = int(pwr)
                    except ValueError:
                        pwr_i = -999
                    vendor, cam = lookup_oui(first)
                    ap_map[first.upper()] = essid
                    aps.append({"bssid": first, "ch": ch, "enc": enc, "pwr": pwr_i,
                                "essid": essid, "vendor": vendor, "cam": cam})
                elif section == "sta" and len(row) >= 6 and len(first) == 17 and first.count(":") == 5:
                    pwr, pkts = row[3].strip(), row[4].strip()
                    bssid = row[5].strip()
                    probes = ", ".join(x.strip() for x in row[6:] if x.strip())
                    try:
                        pwr_i = int(pwr)
                    except ValueError:
                        pwr_i = -999
                    vendor, cam = lookup_oui(first)
                    conn_ap = ap_map.get(bssid.upper(), "") if (len(bssid) == 17 and bssid.count(":") == 5) else ""
                    clients.append({
                        "mac": first, "bssid": bssid if ":" in bssid else "(not associated)",
                        "essid": conn_ap, "pwr": pwr_i, "pkts": pkts,
                        "probes": probes, "vendor": vendor, "cam": cam,
                    })
    except Exception:
        pass
    aps.sort(key=lambda a: a["pwr"], reverse=True)
    clients.sort(key=lambda c: c["pwr"], reverse=True)
    return aps, clients

def _ensure_monitor_silent(iface_name):
    if _iface_driver(iface_name) == "brcmfmac":
        return False, "Built-in brcmfmac does not support monitor mode"
    if _iface_arphrd(iface_name) == 803:
        return True, None
    pre = sudo_prefix()
    for c in (
        pre + ["nmcli", "dev", "disconnect", iface_name],
        pre + ["nmcli", "dev", "set", iface_name, "managed", "no"],
        pre + ["ip", "link", "set", iface_name, "down"],
        pre + ["iw", "dev", iface_name, "set", "type", "monitor"],
        pre + ["ip", "link", "set", iface_name, "up"],
    ):
        subprocess.run(c, capture_output=True, timeout=5)
    if _iface_arphrd(iface_name) != 803:
        subprocess.run(pre + ["ip", "link", "set", iface_name, "down"], capture_output=True)
        subprocess.run(pre + ["iwconfig", iface_name, "mode", "monitor"], capture_output=True)
        subprocess.run(pre + ["ip", "link", "set", iface_name, "up"], capture_output=True)
    return (_iface_arphrd(iface_name) == 803), None

def _build_mac_name_map():
    """Collect MAC->(ip, name) from dnsmasq leases and kernel ARP/neighbor cache."""
    m = {}
    try:
        with open("/var/lib/misc/dnsmasq.leases", errors="replace") as f:
            for ln in f:
                p = ln.split()
                if len(p) >= 4:
                    mac, ip, hn = p[1].upper(), p[2], ("" if p[3] == "*" else p[3])
                    m[mac] = {"ip": ip, "name": hn}
    except OSError:
        pass
    try:
        out = subprocess.run(["ip", "-4", "neigh", "show"], capture_output=True, text=True, timeout=2).stdout
        for ln in out.splitlines():
            p = ln.split()
            if "lladdr" in p:
                ip = p[0]
                mac = p[p.index("lladdr") + 1].upper()
                cur = m.get(mac, {})
                m[mac] = {"ip": ip, "name": cur.get("name", "")}
    except Exception:
        pass
    return m

def resolve_device_name(ip="", mac="", name_map=None):
    """Best-effort hostname resolution: DHCP lease -> PTR -> mDNS (avahi) -> NetBIOS (nmblookup)."""
    if name_map and mac:
        hit = name_map.get(mac.upper())
        if hit:
            if not ip:
                ip = hit.get("ip", "")
            if hit.get("name"):
                return hit["name"]
    if not ip:
        return ""
    try:
        hn = socket.gethostbyaddr(ip)[0]
        if hn and hn != ip:
            return hn.rstrip(".")
    except Exception:
        pass
    if which_cached("avahi-resolve"):
        try:
            r = subprocess.run(["avahi-resolve", "-a", ip], capture_output=True, text=True, timeout=0.9)
            if r.returncode == 0 and "\t" in r.stdout:
                hn = r.stdout.strip().split("\t", 1)[1].strip().rstrip(".")
                if hn and hn != ip:
                    return hn
        except Exception:
            pass
    if which_cached("nmblookup"):
        try:
            r = subprocess.run(["nmblookup", "-A", ip], capture_output=True, text=True, timeout=0.9)
            for ln in r.stdout.splitlines():
                if "<00>" in ln and "<GROUP>" not in ln:
                    hn = ln.strip().split()[0]
                    if hn and hn != ip:
                        return hn
        except Exception:
            pass
    return ""

def scan_wifi_full(iface_name, band="abg", seconds=10):
    """Headless timed scan returning (aps, clients, err_text) for both TUI and Web UI."""
    ok, err = _ensure_monitor_silent(iface_name)
    if not ok:
        return [], [], err or "Could not enter monitor mode"
    tmp_dir = tempfile.mkdtemp(prefix="ikaros-ad-", dir=_shm_dir())
    prefix = os.path.join(tmp_dir, "scan")
    err_path = os.path.join(tmp_dir, "err.txt")
    argv = sudo_prefix() + ["airodump-ng", "--band", band, "--write", prefix, "--output-format", "csv", iface_name]
    err_f = open(err_path, "w")
    try:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=err_f, stdin=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + seconds
        while p.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
    finally:
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGINT)
                p.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:
                    pass
        err_f.close()
    aps, clients = parse_airodump_csv(prefix + "-01.csv")
    ap_ch = {a["bssid"].upper(): a.get("ch", "") for a in aps}
    nmap = _build_mac_name_map()
    for c in clients:
        c["ch"] = ap_ch.get(c.get("bssid", "").upper(), "")
        c["name"] = resolve_device_name(mac=c["mac"], name_map=nmap)
    err_txt = ""
    try:
        err_txt = open(err_path, errors="replace").read().strip()
    except OSError:
        pass
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return aps, clients, err_txt

def _dbm_meter(pwr):
    if pwr <= -120 or pwr == -1:
        return "NO SIGNAL", "[..........]", 0
    pct = max(0, min(100, int((pwr + 95) * 100 / 65)))
    filled = round(pct / 10)
    bar = "[" + ("#" * filled) + ("." * (10 - filled)) + "]"
    if pwr >= -50:
        zone = "VERY CLOSE (HOT)"
    elif pwr >= -68:
        zone = "NEAR (WARM)"
    else:
        zone = "FAR (COLD)"
    return zone, bar, pct

_DBM_RE = re.compile(r"(-?\d+)\s*dBm?\s+signal", re.IGNORECASE)

class DbmTracker:
    """Real-time per-packet dBm tracker using tcpdump RadioTap + EMA smoothing."""
    def __init__(self, iface_name, mac, ch=""):
        self.iface = iface_name
        self.mac = mac.lower()
        self.ch = str(ch or "").strip()
        self.proc = None
        self.running = False
        self.raw_pwr = -999
        self.ema_pwr = -999.0
        self.peak = -999
        self.pkts = 0
        self.last_ts = 0.0
        self.t0 = time.monotonic()
        self.win = collections.deque(maxlen=3)
        self.hist = collections.deque(maxlen=40)
        self._lock = threading.Lock()

    def start(self):
        self.stop()
        _ensure_monitor_silent(self.iface)
        pre = sudo_prefix()
        if self.ch.isdigit():
            subprocess.run(pre + ["iw", "dev", self.iface, "set", "channel", self.ch], capture_output=True, timeout=3)
        bpf = "wlan host %s" % self.mac
        argv = pre + ["tcpdump", "-i", self.iface, "-l", "-n", "-e", bpf]
        self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace", start_new_session=True)
        self.running = True
        self.t0 = time.monotonic()
        threading.Thread(target=self._reader, daemon=True).start()
        if not self.ch.isdigit():
            threading.Thread(target=self._hopper, daemon=True).start()

    def _hopper(self):
        chs = ["1", "6", "11", "3", "9", "36", "40", "44", "48", "149"]
        idx = 0
        pre = sudo_prefix()
        while self.running and self.proc and self.proc.poll() is None:
            if time.monotonic() - self.last_ts > 1.5:
                subprocess.run(pre + ["iw", "dev", self.iface, "set", "channel", chs[idx % len(chs)]], capture_output=True, timeout=2)
                idx += 1
            time.sleep(0.45)

    def _reader(self):
        sa_tok, ta_tok, bss_tok = "sa:" + self.mac, "ta:" + self.mac, "bssid:" + self.mac
        for ln in self.proc.stdout:
            if not self.running:
                break
            low = ln.lower()
            if sa_tok not in low and ta_tok not in low and not (bss_tok in low and "beacon" in low):
                continue
            m = _DBM_RE.search(ln)
            if not m:
                continue
            val = int(m.group(1))
            if not (-115 <= val <= -5):
                continue
            with self._lock:
                self.raw_pwr = val
                self.win.append(val)
                med = sorted(self.win)[len(self.win) // 2]
                self.ema_pwr = float(med) if self.ema_pwr <= -120 else (0.42 * med + 0.58 * self.ema_pwr)
                self.peak = max(self.peak, val)
                self.pkts += 1
                self.last_ts = time.monotonic()
                self.hist.append(int(round(self.ema_pwr)))

    def snapshot(self):
        import math
        with self._lock:
            pwr = int(round(self.ema_pwr)) if self.ema_pwr > -120 else -999
            age = round(time.monotonic() - self.last_ts, 1) if self.last_ts else -1
            elapsed = max(0.5, time.monotonic() - self.t0)
            pps = round(self.pkts / elapsed, 1)
            zone, bar, pct = _dbm_meter(pwr)
            freq_mhz = 5180 if (self.ch.isdigit() and int(self.ch) > 14) else 2437
            dist_m = round(10 ** ((27.55 - (20 * math.log10(freq_mhz)) + abs(pwr)) / 20.0), 1) if pwr > -120 else -1
            return {
                "active": self.running, "pwr": pwr, "raw": self.raw_pwr,
                "peak": self.peak, "pkts": self.pkts, "pps": pps,
                "age": age, "zone": zone, "bar": bar, "pct": pct,
                "dist_m": dist_m, "hist": list(self.hist),
            }

    def stop(self):
        self.running = False
        if self.proc:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            except Exception:
                pass
            self.proc = None

def wifi_track_dbm_screen(scr, st, iface_name, target_mac, target_label, ch=None):
    """Live per-packet dBm signal strength radar (150ms refresh, EMA smoothed)."""
    trk = DbmTracker(iface_name, target_mac, ch or "")
    try:
        trk.start()
    except OSError as e:
        message(scr, st, "dBm Tracker", ["Could not start tcpdump dBm stream:", str(e)])
        return
    scr.timeout(150)
    try:
        while trk.running:
            s = trk.snapshot()
            scr.erase()
            h, w = scr.getmaxyx()
            header(scr, st, "dBm Signal Radar (Real-Time)")
            if h >= 10 and w >= 30:
                draw_frame(scr, 1, h - 2, 1, w - 2)
            put(scr, 3, 3, "Target:  %s (%s)" % (target_label[:26], target_mac), curses.A_BOLD)
            put(scr, 5, 3, "Signal:  %s dBm  (raw %s)  %s" % (
                s["pwr"] if s["pwr"] > -120 else "--",
                s["raw"] if s["raw"] > -120 else "--", s["zone"]),
                curses.color_pair(2 if s["pwr"] >= -68 else 1) | curses.A_BOLD)
            put(scr, 7, 3, "Meter:   %s  %d%%" % (s["bar"], s["pct"]), curses.A_BOLD)
            put(scr, 9, 3, "Peak:    %s dBm  | Pkts: %d (%.1f/s) | Age: %ss" % (
                s["peak"] if s["peak"] > -120 else "--", s["pkts"], s["pps"], s["age"] if s["age"] >= 0 else "-"))
            put(scr, 11, 3, "Channel: %s  | Walk closer: dBm rises toward -30 dBm." % (ch or "auto-hop"))
            put(scr, h - 1, 1, "Press q / x / Esc to stop tracking", curses.A_DIM)
            scr.refresh()
            if scr.getch() in (ord("q"), ord("x"), 27):
                break
    finally:
        scr.timeout(-1)
        trk.stop()

def _run_airodump_timed(scr, st, iface_name, band, seconds=10):
    """Run passive airodump-ng for `seconds` with a live countdown, then return (aps, clients)."""
    tmp_dir = tempfile.mkdtemp(prefix="ikaros-ad-", dir=_shm_dir())
    prefix = os.path.join(tmp_dir, "scan")
    err_path = os.path.join(tmp_dir, "err.txt")
    argv = sudo_prefix() + ["airodump-ng", "--band", band, "--write", prefix, "--output-format", "csv", iface_name]
    err_f = open(err_path, "w")
    try:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=err_f, stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        err_f.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)
        message(scr, st, "Wi-Fi Scan", ["Could not start airodump-ng:", str(e)])
        return [], []
    t0 = time.monotonic()
    scr.timeout(150)
    try:
        while p.poll() is None:
            elapsed = time.monotonic() - t0
            rem = max(0, int(seconds - elapsed + 0.99))
            if elapsed >= seconds:
                break
            scr.erase()
            h, w = scr.getmaxyx()
            header(scr, st, "Wi-Fi > Auto Scan (%ds)" % seconds)
            if h >= 10 and w >= 30:
                draw_frame(scr, 1, h - 2, 1, w - 2)
            dots = "." * (int(elapsed * 3) % 4)
            put(scr, 4, 4, "SCANNING APs & NEARBY DEVICES" + dots, curses.color_pair(2) | curses.A_BOLD)
            put(scr, 6, 4, "Interface: %s   Band: %s" % (iface_name, band))
            put(scr, 8, 4, "Auto-returning with results in: %2ds" % rem, curses.A_BOLD)
            put(scr, h - 1, 1, "Press q / Esc / Space to stop early", curses.A_DIM)
            scr.refresh()
            k = scr.getch()
            if k in (ord("q"), ord("x"), 27, 32):
                break
    finally:
        scr.timeout(-1)
        if p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGINT)
                p.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:
                    pass
        err_f.close()
    aps, clients = parse_airodump_csv(prefix + "-01.csv")
    err_txt = ""
    try:
        err_txt = open(err_path, errors="replace").read().strip()
    except OSError:
        pass
    shutil.rmtree(tmp_dir, ignore_errors=True)
    if not aps and not clients and err_txt:
        message(scr, st, "Wi-Fi Scan Error", ["airodump-ng reported an error:", ""] + err_txt.splitlines()[-8:])
    return aps, clients

def wifi_devices_screen(scr, st, aps, clients, iface_name):
    """Browse connected Wi-Fi devices (cameras, phones, IoT) + which AP they're on, and track dBm."""
    if not clients:
        message(scr, st, "Nearby Wi-Fi Devices", ["No client stations captured in this scan.", "Try a 20s scan for more client activity."])
        return
    pos = 0
    while True:
        items = []
        for c in clients:
            cam_tag = "[CAM/IoT] " if c["cam"] else ""
            ap_str = c["essid"] or c["bssid"]
            v_str = (c["vendor"][:16] + " ") if c["vendor"] else ""
            items.append((cam_tag + c["mac"], "%ddBm | AP:%s | %s" % (c["pwr"], ap_str[:16], v_str), True))
        idx = menu(scr, st, "Nearby Devices (%d)" % len(clients), items, start=pos)
        if idx is None:
            return
        pos = idx
        c = clients[idx]
        ap_ch = next((a["ch"] for a in aps if a["bssid"].upper() == c["bssid"].upper()), None)
        act = menu(scr, st, "Device: " + c["mac"], [
            ("Track Signal (Live dBm)",  "Walk & locate device (%d dBm right now)" % c["pwr"], True),
            ("Copy Device MAC",          "Copy %s to clipboard" % c["mac"], True),
            ("Device Details",           "Vendor: %s | AP: %s | Probes: %s" % (c["vendor"] or "Unknown", c["essid"] or c["bssid"], c["probes"] or "-"), True),
        ])
        if act == 0:
            wifi_track_dbm_screen(scr, st, iface_name, c["mac"], c["vendor"] or c["mac"], ch=ap_ch)
        elif act == 1:
            CLIPBOARD.update(mac=c["mac"], ch=ap_ch or CLIPBOARD.get("ch", ""), essid=c["essid"] or c["vendor"], iface=iface_name)
            _copy_to_sys_clip(c["mac"])
            message(scr, st, "Copied!", ["Copied MAC: " + c["mac"]])
        elif act == 2:
            message(scr, st, "Device Details", [
                "MAC Address:  " + c["mac"],
                "Vendor (OUI): " + (c["vendor"] or "Unknown / Randomized MAC"),
                "Camera/IoT?:  " + ("YES - potential camera/IoT vendor" if c["cam"] else "No"),
                "Signal (dBm): %d dBm" % c["pwr"],
                "Connected AP: " + (c["essid"] or "(none)") + " [" + c["bssid"] + "]",
                "Packets:      " + str(c["pkts"]),
                "Probed SSIDs: " + (c["probes"] or "(none)"),
            ])

def wifi_airodump_easy(scr, st):
    if not which_cached("airodump-ng"):
        message(scr, st, "Airodump Easy", ["airodump-ng not installed (sudo apt install aircrack-ng)."])
        return
    iface = wifi_pick_iface(scr, st, prefer_monitor=True)
    if not iface:
        return
    name = iface["name"]
    if not iface["mon_ok"]:
        message(scr, st, "Airodump Easy", [
            "%s is the Pi's built-in Broadcom (brcmfmac) chip." % name,
            "It cannot run airodump-ng monitor mode.",
            "",
            "Pick the interface marked [rtl88XXau] (your TP-Link USB) instead!"
        ])
        return
    if iface["arphrd"] != 803:
        if confirm(scr, "Switch %s (%s) to MONITOR mode?" % (name, iface["driver"])):
            if not wifi_toggle_monitor(scr, st, name, True):
                return
        else:
            return
    band_idx = menu(scr, st, "Select Wi-Fi Band", [
        ("Dual-Band (2.4 + 5 GHz)", "--band abg (best for Archer T2U Plus)", True),
        ("2.4 GHz Only",            "--band bg (faster sweep)", True),
        ("5 GHz Only",              "--band a", True),
    ])
    if band_idx is None:
        return
    band = ("abg", "bg", "a")[band_idx]
    mode_idx = menu(scr, st, "Scan Mode", [
        ("Auto 10s Scan (Recommended)", "Scans APs + Connected Devices, then auto-returns", True),
        ("Auto 20s Deep Scan",          "Captures more connected clients & probes", True),
        ("Manual Interactive Scan",     "Full airodump-ng screen until Ctrl+C", True),
    ])
    if mode_idx is None:
        return
    if mode_idx in (0, 1):
        aps, clients = _run_airodump_timed(scr, st, name, band, seconds=(10 if mode_idx == 0 else 20))
    else:
        tmp_dir = tempfile.mkdtemp(prefix="ikaros-ad-", dir=_shm_dir())
        prefix = os.path.join(tmp_dir, "scan")
        external(scr, sudo_prefix() + ["airodump-ng", "--band", band, "--write", prefix, "--output-format", "csv", name], pause=False)
        aps, clients = parse_airodump_csv(prefix + "-01.csv")
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if not aps and not clients:
        message(scr, st, "Airodump Easy", ["No APs or devices found during scan.", "Try again or check antenna / band."])
        return
    while True:
        items = [("View Connected Devices (%d)" % len(clients), "See clients -> APs, Vendors (Cam/IoT) & Track dBm", True)]
        for a in aps:
            cam = "[CAM?] " if a["cam"] else ""
            items.append((cam + a["essid"][:18], "CH:%-3s %ddBm %-6s %s" % (a["ch"], a["pwr"], a["enc"][:6], a["bssid"]), True))
        idx = menu(scr, st, "Scan: %d APs, %d Devices" % (len(aps), len(clients)), items, "Enter select AP or View Devices   q back")
        if idx is None:
            return
        if idx == 0:
            wifi_devices_screen(scr, st, aps, clients, name)
            continue
        ap = aps[idx - 1]
        ap_clients = [c for c in clients if c["bssid"].upper() == ap["bssid"].upper()]
        act = menu(scr, st, "AP: " + ap["essid"], [
            ("Track AP Signal (Live dBm)", "Locate AP by dBm (%d dBm)" % ap["pwr"], True),
            ("Clients on this AP (%d)" % len(ap_clients), "See devices connected to " + ap["essid"], bool(ap_clients)),
            ("Copy MAC & Channel",         "Copy %s (CH %s) for Command Builder" % (ap["bssid"], ap["ch"]), True),
            ("Focus Passive Capture",      "airodump-ng -c %s --bssid %s -> loot/wifi/" % (ap["ch"], ap["bssid"]), True),
            ("Save AP Info to Loot",       "Append BSSID/CH/ESSID to loot/wifi/targets.txt", True),
        ])
        if act == 0:
            wifi_track_dbm_screen(scr, st, name, ap["bssid"], ap["essid"], ch=ap["ch"])
        elif act == 1 and ap_clients:
            wifi_devices_screen(scr, st, aps, ap_clients, name)
        elif act == 2:
            CLIPBOARD.update(mac=ap["bssid"], ch=ap["ch"], essid=ap["essid"], iface=name)
            _copy_to_sys_clip(ap["bssid"])
            message(scr, st, "Copied!", [
                "Copied to IKAROS Clipboard:",
                "  MAC (BSSID): " + ap["bssid"],
                "  Channel:     " + ap["ch"],
                "  ESSID:       " + ap["essid"],
            ])
        elif act == 3:
            safe = re.sub(r"[^A-Za-z0-9_-]+", "_", ap["essid"])[:20] or "ap"
            out_pref = os.path.join(profile_dir(st["profile"]), "loot", "wifi", "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), safe))
            run_command(scr, st, "Capture: " + ap["essid"], sudo_prefix() + ["airodump-ng", "-c", ap["ch"], "--bssid", ap["bssid"], "-w", out_pref, name])
        elif act == 4:
            p = os.path.join(profile_dir(st["profile"]), "loot", "wifi", "targets.txt")
            with open(p, "a") as f:
                f.write("%s | ESSID=%s | BSSID=%s | CH=%s | ENC=%s | PWR=%d | VENDOR=%s\n" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), ap["essid"], ap["bssid"], ap["ch"], ap["enc"], ap["pwr"], ap["vendor"]))
            message(scr, st, "Saved", ["Saved target to:", p])

def wifi_set_channel(scr, st):
    """Pick a Wi-Fi interface and set its channel (Copied Channel, 2.4 GHz, 5 GHz, or custom)."""
    iface = wifi_pick_iface(scr, st, prefer_monitor=True)
    if not iface:
        return
    name = iface["name"]
    if iface["type"] == "AP" and not confirm(scr, "WARNING: %s is running your Hotspot (AP). Change channel anyway?" % name):
        return
    opts = []
    if CLIPBOARD.get("ch"):
        opts.append(("Copied Channel: " + CLIPBOARD["ch"], "From last scan (%s)" % CLIPBOARD.get("essid", ""), CLIPBOARD["ch"]))
    for ch in ("1", "6", "11", "36", "40", "44", "48", "149", "153", "157", "161"):
        band = "2.4 GHz" if int(ch) <= 14 else "5 GHz"
        opts.append(("Channel " + ch, band, ch))
    opts.append(("Type Custom Channel...", "Any valid 2.4 / 5 GHz channel", None))
    c_idx = menu(scr, st, "Set Channel on " + name, [(o[0], o[1], True) for o in opts])
    if c_idx is None:
        return
    ch = opts[c_idx][2]
    if ch is None:
        ch = prompt(scr, "Channel number (e.g. 1-13 or 36-165): ", CLIPBOARD.get("ch", "11"))
        if not ch or not ch.isdigit():
            return
    r = subprocess.run(sudo_prefix() + ["iw", "dev", name, "set", "channel", ch], capture_output=True, text=True, timeout=5)
    if r.returncode != 0:
        r2 = subprocess.run(sudo_prefix() + ["iwconfig", name, "channel", ch], capture_output=True, text=True, timeout=5)
        if r2.returncode != 0:
            message(scr, st, "Set Channel", ["Failed to set channel %s on %s:" % (ch, name), r.stderr.strip() or r2.stderr.strip()])
            return
    CLIPBOARD["ch"] = ch
    CLIPBOARD["iface"] = name
    message(scr, st, "Channel Set", ["%s is now tuned to Channel %s!" % (name, ch)])

def wifi_screen(scr, st):
    pos = 0
    while True:
        ifs = list_wifi_ifaces()
        custom_cmds = load_custom_cmds()
        pw = next((c for c in custom_cmds if c.get("name", "").lower() == "protect wifi"), None)
        items = [
            ("Airodump Easy Select", "10s/20s auto-return scan -> Copy MAC & Channel", bool(which_cached("airodump-ng"))),
            ("Set Wi-Fi Channel",    "Tune interface to 2.4/5 GHz or copied channel" + (" (CH %s)" % CLIPBOARD["ch"] if CLIPBOARD.get("ch") else ""), True),
            ("Protect Wifi",         pw["cmd"] if pw else "Not configured yet — press Enter to build", True),
            ("Enable Monitor Mode",  "Safely switch USB adapter (keeps Hotspot safe)", True),
            ("Restore Managed Mode", "Switch monitor interface back to normal", True),
            ("Restart Hotspot (Pi)", "Ensure PiFallback AP runs on built-in Wi-Fi", True),
            ("View Wi-Fi Interfaces","Active: " + (", ".join("%s(%s)" % (f["name"], f["type"]) for f in ifs) or "none"), True),
            ("Saved Wi-Fi Loot",     "Browse captured .cap & targets.txt", True),
        ]
        i = menu(scr, st, "Wi-Fi Tools", items, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            wifi_airodump_easy(scr, st)
        elif i == 1:
            wifi_set_channel(scr, st)
        elif i == 2:
            if not pw:
                pw = build_command_wizard(scr, st, default_name="Protect Wifi")
                if not pw:
                    continue
            act = menu(scr, st, "Protect Wifi", [
                ("Run Protect Wifi",     pw["cmd"], True),
                ("Edit / Rebuild Slots", "Re-configure demo command & slots", True),
            ])
            if act == 0:
                run_built_command(scr, st, pw, save_log=False)
            elif act == 1:
                build_command_wizard(scr, st, default_name="Protect Wifi")
        elif i == 3:
            f = wifi_pick_iface(scr, st, prefer_monitor=False)
            if f:
                wifi_toggle_monitor(scr, st, f["name"], True)
        elif i == 4:
            f = wifi_pick_iface(scr, st, prefer_monitor=True)
            if f:
                wifi_toggle_monitor(scr, st, f["name"], False)
        elif i == 5:
            pre = sudo_prefix()
            subprocess.run(pre + ["nmcli", "con", "modify", "PiFallback", "connection.interface-name", "",
                                  "802-11-wireless.mac-address", "98:FE:54:63:CD:47"], capture_output=True)
            r = subprocess.run(pre + ["nmcli", "con", "up", "PiFallback"], capture_output=True, text=True, timeout=10)
            message(scr, st, "Hotspot (Built-in)", [r.stdout.strip() or r.stderr.strip() or "PiFallback activated!"])
        elif i == 6:
            run_command(scr, st, "Wi-Fi Interfaces", ["iw", "dev"])
        else:
            d = os.path.join(profile_dir(st["profile"]), "loot", "wifi")
            files = sorted(os.listdir(d), reverse=True) if os.path.isdir(d) else []
            message(scr, st, "Wi-Fi Loot", ["Folder: " + d, ""] + (files[:30] or ["(no captures yet)"]))


# ---------- 2B. ETHERNET SNIFFER & INLINE BRIDGE TAP ----------
def eth_list_ifaces():
    out = []
    for nm in sorted(os.listdir("/sys/class/net")) if os.path.isdir("/sys/class/net") else []:
        if nm == "lo" or nm.startswith(("wlan", "p2p", "pan", "bnep", "ikaros-br")):
            continue
        p = "/sys/class/net/" + nm
        try:
            state = open(os.path.join(p, "operstate")).read().strip()
        except OSError:
            state = "unknown"
        try:
            carrier = open(os.path.join(p, "carrier")).read().strip() == "1"
        except OSError:
            carrier = False
        ip4 = ""
        try:
            r = subprocess.run(["ip", "-4", "-br", "addr", "show", nm], capture_output=True, text=True, timeout=2).stdout.strip()
            parts = r.split()
            if len(parts) >= 3:
                ip4 = parts[2]
        except Exception:
            pass
        out.append({"name": nm, "state": state, "carrier": carrier, "ip": ip4, "driver": _iface_driver(nm)})
    return out

def eth_bridge_active():
    return os.path.isdir("/sys/class/net/ikaros-br0")

def eth_bridge_start(port_a, port_b):
    if port_a == port_b:
        return False, "Select two different Ethernet ports"
    pre = sudo_prefix()
    eth_bridge_stop()
    cmds = [
        pre + ["ip", "link", "add", "name", "ikaros-br0", "type", "bridge", "stp_state", "0", "forward_delay", "0", "group_fwd_mask", "65528"],
        pre + ["sysctl", "-qw", "net.ipv6.conf.ikaros-br0.disable_ipv6=1"],
        pre + ["sysctl", "-qw", "net.ipv6.conf.%s.disable_ipv6=1" % port_a],
        pre + ["sysctl", "-qw", "net.ipv6.conf.%s.disable_ipv6=1" % port_b],
        pre + ["ip", "addr", "flush", "dev", port_a],
        pre + ["ip", "addr", "flush", "dev", port_b],
        pre + ["ip", "link", "set", port_a, "promisc", "on", "up"],
        pre + ["ip", "link", "set", port_b, "promisc", "on", "up"],
        pre + ["ip", "link", "set", port_a, "master", "ikaros-br0"],
        pre + ["ip", "link", "set", port_b, "master", "ikaros-br0"],
        pre + ["ip", "addr", "flush", "dev", "ikaros-br0"],
        pre + ["ip", "link", "set", "ikaros-br0", "promisc", "on", "up"],
    ]
    for c in cmds:
        r = subprocess.run(c, capture_output=True, text=True, timeout=5)
        if r.returncode != 0 and c[len(pre)] != "sysctl":
            eth_bridge_stop()
            return False, (r.stderr.strip() or "Failed creating stealth bridge")
    return True, "Stealth inline bridge ikaros-br0 active (%s <-> %s)" % (port_a, port_b)

def eth_bridge_stop():
    pre = sudo_prefix()
    if os.path.isdir("/sys/class/net/ikaros-br0"):
        subprocess.run(pre + ["ip", "link", "set", "ikaros-br0", "down"], capture_output=True, timeout=4)
        subprocess.run(pre + ["ip", "link", "del", "ikaros-br0"], capture_output=True, timeout=4)
    return True

def ethsniff_cli(mode, iface, bpf=None):
    """Scapy-based Flipper-style live packet feed & passive ARP watch."""
    try:
        from scapy.all import sniff, IP, IPv6, ARP, TCP, UDP, ICMP, DNS
    except ImportError:
        sys.exit("scapy not installed (sudo apt install python3-scapy)")
    seen = {}
    def _proto(pkt):
        if pkt.haslayer(ARP): return "ARP"
        if pkt.haslayer(DNS): return "DNS"
        if pkt.haslayer(TCP): return "TCP"
        if pkt.haslayer(UDP): return "UDP"
        if pkt.haslayer(ICMP): return "ICMP"
        return "OTHER"
    def onpkt(pkt):
        ts = time.strftime("%H:%M:%S")
        if mode == "arp":
            if not pkt.haslayer(ARP) or pkt[ARP].op not in (1, 2):
                return
            ip, mac = pkt[ARP].psrc, pkt[ARP].hwsrc
            if ip in ("0.0.0.0", ""):
                return
            v, _ = lookup_oui(mac)
            vend = (" (%s)" % v) if v != "Unknown" else ""
            if ip not in seen:
                seen[ip] = mac
                print("%s [NEW] %-15s -> %s%s" % (ts, ip, mac, vend), flush=True)
            elif seen[ip] != mac:
                print("%s [!] MAC CHANGED %-15s: %s -> %s%s (possible ARP spoof)" % (ts, ip, seen[ip], mac, vend), flush=True)
                seen[ip] = mac
            return
        pr = _proto(pkt)
        if pkt.haslayer(ARP):
            a = pkt[ARP]
            print("%s %-5s %-15s -> %-15s who-has/is-at" % (ts, pr, a.psrc, a.pdst), flush=True)
            return
        ipl = pkt[IP] if pkt.haslayer(IP) else (pkt[IPv6] if pkt.haslayer(IPv6) else None)
        if ipl is None:
            print("%s %-5s %s" % (ts, pr, pkt.summary()), flush=True)
            return
        ports = ""
        if pkt.haslayer(TCP): ports = ":%d->:%d" % (pkt[TCP].sport, pkt[TCP].dport)
        elif pkt.haslayer(UDP): ports = ":%d->:%d" % (pkt[UDP].sport, pkt[UDP].dport)
        print("%s %-5s %-15s %-13s -> %-15s %dB" % (ts, pr, ipl.src, ports, ipl.dst, len(pkt)), flush=True)
    print("Scapy %s on %s (Ctrl+C to stop)" % (mode, iface), flush=True)
    sniff(iface=iface, prn=onpkt, store=False, filter=("arp" if mode == "arp" else (bpf or None)))

def eth_screen(scr, st):
    pos = 0
    while True:
        ifs = eth_list_ifaces()
        br_on = eth_bridge_active()
        tcp_ok = bool(which_cached("tcpdump"))
        items = [
            ("Sniff Single Ethernet Port", "Select eth0 / USB-Eth -> Live stream + save .pcap", tcp_ok),
            ("Inline Bridge Tap (2-Port)", "Bridge Port A <-> Port B & sniff all passing traffic", tcp_ok and len(ifs) >= 2),
            ("Stop Inline Bridge (br0)",   "ACTIVE (ikaros-br0)" if br_on else "not active", br_on),
            ("Passive ARP Watch (Scapy)",  "Live new-device & MAC-change / spoof alerts", bool(ifs)),
            ("Scapy Live Packet Feed",     "Color/compact 1-line-per-packet monitor", bool(ifs)),
            ("Ethernet Interfaces",        ", ".join("%s(%s)" % (f["name"], "LINK" if f["carrier"] else "DOWN") for f in ifs) or "none", True),
            ("Saved Ethernet Captures",    "Browse .pcap files in loot/eth/", True),
        ]
        i = menu(scr, st, "Ethernet Sniffer", items, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            if not ifs:
                message(scr, st, "Eth Sniffer", ["No Ethernet ports found."])
                continue
            pick = menu(scr, st, "Select Ethernet Port to Sniff",
                        [(f["name"], "link=%s  ip=%s  drv=%s" % ("UP" if f["carrier"] else "DOWN", f["ip"] or "-", f["driver"]), True) for f in ifs])
            if pick is None:
                continue
            ifn = ifs[pick]["name"]
            flt = menu(scr, st, "Capture Filter on " + ifn, [
                ("All Traffic",         "Full capture (saves .pcap)", ""),
                ("HTTP / DNS / DHCP",   "Ports 80, 53, 67, 68", "port 80 or port 53 or port 67 or port 68"),
                ("ARP & Discovery",     "ARP, mDNS (5353), SSDP (1900)", "arp or port 5353 or port 1900"),
                ("TLS / HTTPS Headers", "Port 443 ClientHello/SNI", "tcp port 443"),
                ("Custom BPF Filter",   "Type tcpdump expression", "CUSTOM"),
            ])
            if flt is None:
                continue
            bpf = ("", "port 80 or port 53 or port 67 or port 68", "arp or port 5353 or port 1900", "tcp port 443", "CUSTOM")[flt]
            if bpf == "CUSTOM":
                bpf = prompt(scr, "BPF filter (e.g. host 192.168.1.50): ", "")
                if bpf is None:
                    continue
            fn = "%s-%s.pcap" % (time.strftime("%Y%m%d-%H%M%S"), ifn)
            shm_pcap = os.path.join(_shm_dir(), "ikaros-" + fn)
            pcap = os.path.join(profile_dir(st["profile"]), "loot", "eth", fn)
            os.makedirs(os.path.dirname(pcap), exist_ok=True)
            argv = sudo_prefix() + ["tcpdump", "-i", ifn, "-nn", "-l", "-U", "--print", "-w", shm_pcap] + (shlex.split(bpf) if bpf else [])
            run_command(scr, st, "Eth Sniff (RAM): " + ifn, argv)
            if os.path.isfile(shm_pcap):
                shutil.move(shm_pcap, pcap)
                message(scr, st, "Capture Saved", ["Flushed RAM buffer to:", pcap, "Size: %d bytes" % os.path.getsize(pcap)])
        elif i == 1:
            if len(ifs) < 2:
                message(scr, st, "Inline Bridge", ["Plug in a second USB Ethernet adapter first (need 2 Ethernet ports)."])
                continue
            p1 = menu(scr, st, "Select Port A (Network / Router)", [(f["name"], "link=%s ip=%s" % ("UP" if f["carrier"] else "DOWN", f["ip"] or "-"), True) for f in ifs])
            if p1 is None:
                continue
            rem_ifs = [f for j, f in enumerate(ifs) if j != p1]
            p2 = menu(scr, st, "Select Port B (Target Device)", [(f["name"], "link=%s ip=%s" % ("UP" if f["carrier"] else "DOWN", f["ip"] or "-"), True) for f in rem_ifs])
            if p2 is None:
                continue
            pa, pb = ifs[p1]["name"], rem_ifs[p2]["name"]
            ok, msg = eth_bridge_start(pa, pb)
            if not ok:
                message(scr, st, "Bridge Error", [msg])
                continue
            fn = "%s-bridge-%s-%s.pcap" % (time.strftime("%Y%m%d-%H%M%S"), pa, pb)
            shm_pcap = os.path.join(_shm_dir(), "ikaros-" + fn)
            pcap = os.path.join(profile_dir(st["profile"]), "loot", "eth", fn)
            os.makedirs(os.path.dirname(pcap), exist_ok=True)
            argv = sudo_prefix() + ["tcpdump", "-i", "ikaros-br0", "-nn", "-l", "-U", "--print", "-w", shm_pcap]
            run_command(scr, st, "Stealth Bridge Sniff (RAM): %s <-> %s" % (pa, pb), argv)
            if os.path.isfile(shm_pcap):
                shutil.move(shm_pcap, pcap)
                message(scr, st, "Bridge Capture Saved", ["Flushed RAM buffer to:", pcap, "Size: %d bytes" % os.path.getsize(pcap)])
            if confirm(scr, "Tear down inline bridge ikaros-br0 now?"):
                eth_bridge_stop()
        elif i == 2 and br_on:
            eth_bridge_stop()
            message(scr, st, "Bridge Stopped", ["ikaros-br0 removed."])
        elif i in (3, 4):
            pick = menu(scr, st, "Select Interface", [(f["name"], "link=%s ip=%s" % ("UP" if f["carrier"] else "DOWN", f["ip"] or "-"), True) for f in ifs])
            if pick is None:
                continue
            ifn = ifs[pick]["name"]
            if i == 3:
                run_command(scr, st, "Passive ARP Watch: " + ifn, sudo_prefix() + [sys.executable, os.path.abspath(__file__), "--ethsniff", "arp", ifn])
            else:
                bpf = prompt(scr, "Optional BPF filter (blank = all): ", "")
                if bpf is None:
                    continue
                argv = sudo_prefix() + [sys.executable, os.path.abspath(__file__), "--ethsniff", "live", ifn] + (["--filter", bpf] if bpf.strip() else [])
                run_command(scr, st, "Scapy Live: " + ifn, argv)
        elif i == 5:
            lines = ["%s: link=%s ip=%s drv=%s" % (f["name"], "UP" if f["carrier"] else "DOWN", f["ip"] or "-", f["driver"]) for f in ifs]
            message(scr, st, "Ethernet Interfaces", lines or ["No Ethernet interfaces found."])
        else:
            d = os.path.join(profile_dir(st["profile"]), "loot", "eth")
            files = sorted(os.listdir(d), reverse=True) if os.path.isdir(d) else []
            if not files:
                message(scr, st, "Saved Captures", ["No .pcap files yet."])
                continue
            j = menu(scr, st, "Saved .pcap Captures", [(fn, "%d bytes" % os.path.getsize(os.path.join(d, fn)), True) for fn in files])
            if j is not None:
                run_command(scr, st, "Read: " + files[j], ["tcpdump", "-nn", "-r", os.path.join(d, files[j])])


# ---------- 3. BLUETOOTH SCANNER ----------
def bluetooth_screen(scr, st):
    pos = 0
    last_devs = []
    while True:
        bt_ok = bool(which_cached("bluetoothctl"))
        items = [
            ("Scan Bluetooth (10s)",  "Discover nearby BLE & Classic devices", bt_ok),
            ("Scan Bluetooth (20s)",  "Longer deep discovery scan", bt_ok),
            ("Discovered Devices",    "%d devices from last scan - inspect/save" % len(last_devs), bool(last_devs)),
            ("Pair Phone (BT PAN)",   "Backup SSH/Mosh over Bluetooth at 10.43.0.1", bt_ok),
            ("Adapter Status (hci0)", "Check hciconfig & power state", bool(which_cached("hciconfig"))),
            ("Saved BT Scans",        "View saved Bluetooth scan logs", True),
        ]
        i = menu(scr, st, "Bluetooth", items, start=pos)
        if i is None:
            return
        pos = i
        if i in (0, 1):
            dur = 10 if i == 0 else 20
            scr.erase()
            header(scr, st, "Bluetooth > Scanning")
            put(scr, 4, 4, "Scanning Bluetooth (BLE + Classic) for %ds..." % dur, curses.color_pair(2) | curses.A_BOLD)
            put(scr, 6, 4, "Please wait (auto-stops cleanly)...")
            scr.refresh()
            try:
                subprocess.run(["bluetoothctl", "--timeout", str(dur), "scan", "on"], capture_output=True, text=True, timeout=dur + 5)
                out = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True, timeout=5).stdout
            except Exception as e:
                message(scr, st, "Bluetooth", ["Scan error:", str(e)])
                continue
            devs = []
            for line in out.splitlines():
                m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s*(.*)", line.strip())
                if m:
                    devs.append({"mac": m.group(1), "name": m.group(2).strip() or "<unnamed>"})
            last_devs = devs
            if confirm(scr, "Found %d Bluetooth devices! Save scan to loot/bt/?" % len(devs)):
                fn = os.path.join(profile_dir(st["profile"]), "loot", "bt", "%s-bt-scan.txt" % time.strftime("%Y%m%d-%H%M%S"))
                with open(fn, "w") as f:
                    for d in devs:
                        f.write("%s  %s\n" % (d["mac"], d["name"]))
                message(scr, st, "Bluetooth", ["Saved %d devices to:" % len(devs), fn])
        elif i == 2:
            if not last_devs:
                continue
            dpos = 0
            while True:
                j = menu(scr, st, "Bluetooth Devices (%d)" % len(last_devs),
                         [(d["name"][:22], d["mac"], True) for d in last_devs], start=dpos)
                if j is None:
                    break
                dpos = j
                mac = last_devs[j]["mac"]
                try:
                    info = subprocess.run(["bluetoothctl", "info", mac], capture_output=True, text=True, timeout=5).stdout
                except Exception as e:
                    info = str(e)
                message(scr, st, "BT Info: " + mac, info.splitlines() or ["No info available."])
        elif i == 3:
            subprocess.run(["bluetoothctl", "power", "on"], capture_output=True)
            subprocess.run(["bluetoothctl", "pairable", "on"], capture_output=True)
            subprocess.run(["bluetoothctl", "discoverable", "on"], capture_output=True)
            message(scr, st, "Bluetooth PAN Backup", [
                "Pi is now DISCOVERABLE & PAIRABLE!",
                "",
                "On your phone:",
                "  1. Open Bluetooth Settings -> pair with 'kari'",
                "  2. Connect SSH / Mosh to:  ikaros@10.43.0.1",
                "",
                "Works even if Wi-Fi Hotspot is down!"
            ])
        elif i == 4:
            run_command(scr, st, "Bluetooth Adapter", ["hciconfig", "-a"])
        else:
            d = os.path.join(profile_dir(st["profile"]), "loot", "bt")
            files = sorted(os.listdir(d), reverse=True) if os.path.isdir(d) else []
            if not files:
                message(scr, st, "Saved BT Scans", ["No saved scans yet."])
                continue
            j = menu(scr, st, "Saved BT Scans", [(fn, d, True) for fn in files])
            if j is not None:
                try:
                    message(scr, st, files[j], open(os.path.join(d, files[j])).read().splitlines())
                except OSError as e:
                    message(scr, st, "Error", [str(e)])


# ---------- 3B. IPHONE GPS SPOOFER (VANISH / pymobiledevice3) ----------
VANISH_PRESETS = {
    "paris":      (48.8584, 2.2945),
    "newyork":    (40.7580, -73.9855),
    "london":     (51.5007, -0.1246),
    "tokyo":      (35.6595, 139.7005),
    "sydney":     (-33.8568, 151.2153),
    "dubai":      (25.1972, 55.2744),
    "athens":     (37.9715, 23.7257),
    "losangeles": (34.1016, -118.3267),
    "rio":        (-22.9519, -43.2105),
    "cairo":      (29.9792, 31.1342),
}
_VANISH = {"proc": None, "tunnel": None, "active": False, "label": "", "lat": 0.0, "lon": 0.0, "ios17": False}

def vanish_geocode(query):
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "limit": 1})
    req = urllib.request.Request(url, headers={"User-Agent": "ikaros-vanish/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    if not data:
        raise ValueError("No result for '%s'" % query)
    return float(data[0]["lat"]), float(data[0]["lon"]), data[0]["display_name"]

def vanish_resolve(target_str):
    parts = str(target_str or "").strip().split()
    if len(parts) == 2:
        try:
            la, lo = float(parts[0]), float(parts[1])
            return la, lo, "custom coordinates"
        except ValueError:
            pass
    q = " ".join(parts)
    key = q.lower().replace(" ", "")
    if key in VANISH_PRESETS:
        la, lo = VANISH_PRESETS[key]
        return la, lo, key
    return vanish_geocode(q)

def _pmd3_bin():
    return shutil.which("pymobiledevice3") or next(
        (p for p in ("/usr/local/bin/pymobiledevice3", os.path.join(_real_user_home(), ".local/bin/pymobiledevice3"), os.path.expanduser("~/.local/bin/pymobiledevice3")) if os.path.isfile(p)),
        None,
    )

def _vanish_sim_cmd(action, lat=None, lon=None, tunnel=False):
    base = [_pmd3_bin() or "pymobiledevice3", "developer", "dvt", "simulate-location", action]
    if tunnel:
        base += ["--tunnel", ""]
    if action == "set":
        base += ["--", str(lat), str(lon)]
    return base

def _vanish_usb_info():
    pmd = _pmd3_bin()
    if not pmd:
        return None
    try:
        r = subprocess.run([pmd, "usbmux", "list"], capture_output=True, text=True, timeout=6)
        data = json.loads(r.stdout or "[]")
        if isinstance(data, list) and data:
            d = data[0]
            ver = str(d.get("ProductVersion", "0"))
            maj = int(ver.split(".")[0]) if ver.split(".")[0].isdigit() else 0
            return {"udid": d.get("Identifier", ""), "name": d.get("DeviceName", "iPhone"),
                    "model": d.get("ProductType", ""), "version": ver, "major": maj}
    except Exception:
        pass
    return None

def vanish_pair():
    pmd = _pmd3_bin()
    if not pmd:
        return False, "pymobiledevice3 not installed"
    try:
        r = subprocess.run([pmd, "lockdown", "pair"], capture_output=True, text=True, timeout=20)
        out = (r.stdout + r.stderr).strip()
        if r.returncode == 0:
            return True, "iPhone paired & trusted (USB-only)!"
        if "refused" in out.lower() or "dialog" in out.lower():
            return False, "Unlock iPhone, tap 'Trust', enter passcode, then click Pair again."
        return False, out or "Pair failed"
    except Exception as e:
        return False, str(e)

def vanish_doctor():
    pmd = _pmd3_bin()
    usb = shutil.which("usbmuxd") or next((p for p in ("/usr/sbin/usbmuxd", "/sbin/usbmuxd") if os.path.isfile(p)), None)
    dev = _vanish_usb_info()
    lines = [
        "pymobiledevice3: " + ("found (" + pmd + ")" if pmd else "MISSING -> pip3 install --break-system-packages pymobiledevice3"),
        "usbmuxd:         " + ("found (" + usb + ")" if usb else "MISSING -> sudo apt install usbmuxd"),
        "tunneld (iOS17): " + ("RUNNING" if (_VANISH["tunnel"] and _VANISH["tunnel"].poll() is None) else "off (auto-starts on iOS 17+)"),
    ]
    if dev:
        lines += ["", "iPhone USB: %s (%s, iOS %s)" % (dev["name"], dev["model"], dev["version"])]
        r = subprocess.run([pmd, "lockdown", "info"], capture_output=True, text=True, timeout=6)
        if r.returncode == 0:
            lines.append("Trust status: PAIRED / TRUSTED")
        else:
            lines.append("Trust status: NOT TRUSTED YET -> Unlock iPhone & tap 'Trust'")
    else:
        lines += ["", "No iPhone detected. Plug in via USB, unlock, tap Trust, and enable Developer Mode."]
    return lines

def vanish_stop(ios17=None):
    if _VANISH["proc"]:
        try:
            os.killpg(os.getpgid(_VANISH["proc"].pid), signal.SIGTERM)
        except Exception:
            pass
        _VANISH["proc"] = None
    _VANISH["active"] = False
    dev = _vanish_usb_info()
    t = _VANISH["ios17"] if ios17 is None else bool(ios17)
    if dev and dev["major"] >= 17:
        t = True
    if _pmd3_bin():
        try:
            r = subprocess.run(_vanish_sim_cmd("clear", tunnel=t), capture_output=True, text=True, timeout=10)
            return r.returncode == 0, (r.stdout + r.stderr).strip()
        except Exception as e:
            return False, str(e)
    return True, "Cleared"

def _tunneld_tunnels():
    try:
        with urllib.request.urlopen("http://127.0.0.1:49151/", timeout=1.5) as r:
            return json.loads(r.read().decode() or "{}")
    except Exception:
        return None

def _ensure_tunneld_ready(udid=""):
    tuns = _tunneld_tunnels()
    if tuns is not None and (tuns or not udid):
        if not udid or udid in tuns:
            return True, "tunneld ready"
    if tuns is not None:
        subprocess.run(sudo_prefix() + ["pkill", "-f", "remote tunneld"], capture_output=True, timeout=3)
        time.sleep(0.5)
    pmd = _pmd3_bin()
    if not pmd:
        return False, "pymobiledevice3 not installed"
    p = subprocess.Popen(sudo_prefix() + [pmd, "remote", "tunneld"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    _VANISH["tunnel"] = p
    for _ in range(16):
        time.sleep(0.5)
        tuns = _tunneld_tunnels()
        if tuns and (not udid or udid in tuns):
            return True, "tunneld ready"
    return False, "tunneld started but no iPhone tunnel appeared (unlock iPhone & tap Trust)"

def vanish_start(target_str, ios17=False):
    if not _pmd3_bin():
        return False, "pymobiledevice3 not installed (run Doctor or Install Dependencies)"
    try:
        lat, lon, label = vanish_resolve(target_str)
    except Exception as e:
        return False, str(e)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return False, "Coordinates out of range"
    dev = _vanish_usb_info()
    if dev and dev["major"] >= 17:
        ios17 = True
    if ios17:
        ok_t, msg_t = _ensure_tunneld_ready(dev["udid"] if dev else "")
        if not ok_t:
            return False, "iOS %s requires tunneld: %s" % (dev["version"] if dev else "17+", msg_t)
    vanish_stop(ios17=ios17)
    p = subprocess.Popen(_vanish_sim_cmd("set", lat, lon, tunnel=ios17),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    time.sleep(3.0)
    if p.poll() not in (None, 0):
        err = (p.stdout.read() if p.stdout else "").strip()
        if "refused to trust" in err.lower() or "pairing" in err.lower():
            return False, "iPhone not trusted yet! Unlock your iPhone, tap 'Trust', enter passcode, and try again."
        if "developer" in err.lower():
            return False, "Enable Settings > Privacy & Security > Developer Mode ON on your iPhone, then retry."
        return False, err or "Failed to lock location"
    _VANISH.update(proc=p, active=True, label=label, lat=lat, lon=lon, ios17=bool(ios17))
    return True, "Locked at %s (%.4f, %.4f)%s" % (label, lat, lon, " [iOS 17+ tunnel]" if ios17 else "")

def vanish_tunnel_toggle():
    if _VANISH["tunnel"] and _VANISH["tunnel"].poll() is None:
        try:
            os.killpg(os.getpgid(_VANISH["tunnel"].pid), signal.SIGTERM)
        except Exception:
            pass
        _VANISH["tunnel"] = None
        return False, "tunneld stopped"
    pmd = _pmd3_bin()
    if not pmd:
        return False, "pymobiledevice3 not installed"
    p = subprocess.Popen(sudo_prefix() + [pmd, "remote", "tunneld"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(1.2)
    if p.poll() is not None:
        return False, "tunneld failed to start"
    _VANISH["tunnel"] = p
    return True, "tunneld running (iOS 17+)"

def vanish_screen(scr, st):
    pos = 0
    while True:
        pmd_ok = bool(_pmd3_bin())
        tun_on = bool(_VANISH["tunnel"] and _VANISH["tunnel"].poll() is None)
        stat = ("LOCKED: %s (%.4f, %.4f)" % (_VANISH["label"], _VANISH["lat"], _VANISH["lon"])) if _VANISH["active"] else "Real GPS (idle)"
        items = [
            ("Lock Location (Presets)",    "Paris, Tokyo, Athens, NYC, London, Dubai... (" + stat + ")", pmd_ok),
            ("Lock Location (Place/Coord)","Enter 'lat lon' or city/landmark name", pmd_ok),
            ("Clear / Restore Real GPS",   "Stop simulation and restore real location", pmd_ok),
            ("iOS 17+ Tunneld Toggle",     "ACTIVE (tunneld running)" if tun_on else "off (required for iOS 17+)", pmd_ok),
            ("Doctor (Check iPhone USB)",  "Verify pymobiledevice3, usbmuxd & trusted iPhone", True),
            ("Install pymobiledevice3",    "Install usbmuxd + pymobiledevice3 via pip3", True),
        ]
        i = menu(scr, st, "iPhone GPS (Vanish)", items, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            pkeys = list(VANISH_PRESETS.keys())
            pick = menu(scr, st, "Vanish GPS Presets", [(k.title(), "%.4f, %.4f" % VANISH_PRESETS[k], True) for k in pkeys])
            if pick is None:
                continue
            ok, msg = vanish_start(pkeys[pick], ios17=tun_on)
            message(scr, st, "iPhone GPS", [msg])
        elif i == 1:
            tgt = prompt(scr, "Target (lat lon or place name): ", "")
            if not tgt:
                continue
            ok, msg = vanish_start(tgt, ios17=tun_on)
            message(scr, st, "iPhone GPS", [msg])
        elif i == 2:
            ok, msg = vanish_stop(ios17=tun_on)
            message(scr, st, "iPhone GPS", ["Real GPS restored." if ok else msg])
        elif i == 3:
            on, msg = vanish_tunnel_toggle()
            message(scr, st, "iOS 17+ Tunneld", [msg])
        elif i == 4:
            message(scr, st, "Vanish Doctor", vanish_doctor())
        elif i == 5:
            run_command(scr, st, "Install Vanish Deps", sudo_prefix() + ["pip3", "install", "--break-system-packages", "pymobiledevice3"])


# ---------- 4. NMAP SAVE STUDIO ----------
def nmap_screen(scr, st):
    if not which_cached("nmap"):
        message(scr, st, "Nmap Studio", ["nmap is not installed (sudo apt install nmap)."])
        return
    pos = 0
    while True:
        d = os.path.join(profile_dir(st["profile"]), "loot", "nmap")
        saved = sorted(os.listdir(d), reverse=True) if os.path.isdir(d) else []
        items = [(name, "[%s] %s" % (flags, desc), True) for name, flags, desc in NMAP_PRESETS]
        items.append(("Browse Saved Results", "%d files in loot/nmap/" % len(saved), True))
        i = menu(scr, st, "Nmap Save Studio", items, start=pos)
        if i is None:
            return
        pos = i
        if i == len(NMAP_PRESETS):
            if not saved:
                message(scr, st, "Nmap Results", ["No saved Nmap scans yet."])
                continue
            j = menu(scr, st, "Saved Nmap Scans", [(fn, "%d bytes" % os.path.getsize(os.path.join(d, fn)), True) for fn in saved])
            if j is not None:
                try:
                    message(scr, st, saved[j], open(os.path.join(d, saved[j]), errors="replace").read().splitlines()[:2000])
                except OSError as e:
                    message(scr, st, "Error", [str(e)])
            continue
        pname, flags, _ = NMAP_PRESETS[i]
        if flags == "CUSTOM":
            flags = prompt(scr, "Nmap flags (e.g. -sC -sV -p 22,80,443): ", "-sV -T4")
            if not flags:
                continue
        target = prompt(scr, "Target (IP, CIDR, or domain): ", _default_subnet())
        if not target or target.startswith("-"):
            continue
        fmt_idx = menu(scr, st, "Save Nmap Output Format", [
            ("Normal Text (-oN .txt)",  "Human-readable report (recommended)", True),
            ("All Formats (-oA)",       "Saves .nmap + .xml + .gnmap", True),
            ("XML Only (-oX .xml)",     "For Metasploit / parsers", True),
            ("Grepable (-oG .gnmap)",   "Easy grep parsing", True),
            ("Do Not Save",             "View output only", True),
        ])
        if fmt_idx is None:
            continue
        argv = (sudo_prefix() if ("-sU" in flags or "-O" in flags or "-sS" in flags) else []) + ["nmap"] + shlex.split(flags)
        out_file = None
        if fmt_idx < 4:
            safe_t = re.sub(r"[^A-Za-z0-9._-]+", "_", target)[:24]
            default_nm = "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), safe_t)
            base_nm = prompt(scr, "Save filename (no ext): ", default_nm) or default_nm
            base_path = os.path.join(d, re.sub(r"[^A-Za-z0-9._-]+", "_", base_nm))
            if fmt_idx == 0:
                out_file = base_path + ".txt"
                argv += ["-oN", out_file]
            elif fmt_idx == 1:
                out_file = base_path + ".nmap"
                argv += ["-oA", base_path]
            elif fmt_idx == 2:
                out_file = base_path + ".xml"
                argv += ["-oX", out_file]
            elif fmt_idx == 3:
                out_file = base_path + ".gnmap"
                argv += ["-oG", out_file]
        argv.append(target)
        run_command(scr, st, "Nmap: " + pname, argv, logfile=None)
        if out_file and os.path.exists(out_file):
            message(scr, st, "Nmap Saved", ["Scan results saved to:", out_file])


# ---------- 5. INTERACTIVE COMMAND BUILDER & CUSTOM COMMANDS ----------
def build_command_wizard(scr, st, default_name=""):
    """Save a demo command; every space-separated word becomes editable when you press Run."""
    nm = prompt(scr, "Command name (e.g. Protect Wifi): ", default_name)
    if not nm:
        return None
    demo = prompt(scr, "Enter full demo command: ")
    if not demo:
        return None
    try:
        tokens = shlex.split(demo)
    except ValueError:
        tokens = demo.split()
    if not tokens:
        return None
    parts = [{"demo": tok, "label": "Word %d" % (i + 1)} for i, tok in enumerate(tokens)]
    rec = {
        "name": nm,
        "cmd": demo,
        "parts": parts,
        "desc": "Editable command (%d words)" % len(parts),
        "interactive": False,  # Always use iOS-friendly q-to-stop live viewer!
    }
    cmds = load_custom_cmds()
    cmds = [c for c in cmds if c.get("name") != nm]
    cmds.append(rec)
    save_custom_cmds(cmds)
    message(scr, st, "Command Saved", [
        "Saved '%s' (%d editable words)!" % (nm, len(parts)),
        "",
        "Demo: " + demo,
        "",
        "When you press Run, you can modify any space-separated word or run as-is."
    ])
    return rec

def run_built_command(scr, st, c, save_log=False):
    """Interactive Word-by-Word Editor before running: every space-separated token
    from the demo command can be modified (with demo hint + copied MAC/CH/iface) or run as-is."""
    parts = c.get("parts")
    if not parts:
        try:
            toks = shlex.split(c["cmd"])
        except ValueError:
            toks = c["cmd"].split()
        parts = [{"demo": tok, "label": "Word %d" % (i + 1)} for i, tok in enumerate(toks)]
    values = [pt["demo"] for pt in parts]
    ifs = [f["name"] for f in list_wifi_ifaces()]
    pos = 0
    while True:
        preview = shlex.join(values)
        items = [(">>> RUN NOW", preview[:72], True)]
        for idx, pt in enumerate(parts):
            cur = values[idx]
            demo_v = pt["demo"]
            changed = " [EDITED]" if cur != demo_v else ""
            items.append(("Word %d: %s" % (idx + 1, cur[:20]), "demo: %s%s" % (demo_v, changed), True))
        items.append(("+ Add Extra Word", "Append another argument to this command", True))
        items.append(("Reset All to Demo", "Restore all words back to original demo command", True))
        i = menu(scr, st, "Run: " + c["name"], items,
                 "Enter edit word or RUN NOW   q cancel", start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            cmdline = shlex.join(values)
            break
        if i == len(parts) + 1:
            extra = prompt(scr, "Add argument: ")
            if extra:
                parts.append({"demo": extra, "label": "Word %d" % (len(parts) + 1)})
                values.append(extra)
            continue
        if i == len(parts) + 2:
            values = [pt["demo"] for pt in parts]
            continue
        widx = i - 1
        demo_val = parts[widx]["demo"]
        cur_val = values[widx]
        opts = []
        if CLIPBOARD.get("mac"):
            opts.append(("Copied MAC: " + CLIPBOARD["mac"], "From 10s scan (%s)" % CLIPBOARD.get("essid", ""), CLIPBOARD["mac"]))
        if CLIPBOARD.get("ch"):
            opts.append(("Copied Channel: " + CLIPBOARD["ch"], "From 10s scan", CLIPBOARD["ch"]))
        for ifn in ifs:
            opts.append(("Interface: " + ifn, "Detected Wi-Fi adapter", ifn))
        opts.append(("Type Custom Value...", "Demo was: " + demo_val, None))
        opts.append(("Keep / Reset Demo: " + demo_val, "Original word from demo command", demo_val))
        opts.append(("Remove This Word", "Delete word %d from this run" % (widx + 1), "__REMOVE__"))
        choice = menu(scr, st, "Edit Word %d (demo: %s)" % (widx + 1, demo_val),
                      [(o[0], o[1], True) for o in opts],
                      "Current: %s  |  Demo: %s   q back" % (cur_val, demo_val))
        if choice is None:
            continue
        chosen = opts[choice][2]
        if chosen == "__REMOVE__":
            if len(values) > 1:
                parts.pop(widx)
                values.pop(widx)
                pos = max(0, pos - 1)
        elif chosen is None:
            typed = prompt(scr, "Word %d (demo was '%s'): " % (widx + 1, demo_val), cur_val)
            if typed is not None and typed != "":
                values[widx] = typed
        else:
            values[widx] = chosen
    # Always run in IKAROS live viewer so pressing 'q' or 'x' stops cleanly on iOS SSH (no Ctrl+C needed!)
    log = os.path.join(profile_dir(st["profile"]), "logs", "%s-%s.log" % (
        time.strftime("%Y%m%d-%H%M%S"), re.sub(r"[^a-z0-9]+", "-", c["name"].lower()))) if save_log else None
    run_command(scr, st, c["name"], cmdline, logfile=log, shell=True)

UPLOADS_DIR = os.path.join(os.path.dirname(HOME), "uploads")

def send_to_second_term(cmd_str):
    """Send a shell command or python3 script to the 2nd tmux pane (ikaros-split:0.1)."""
    if not which_cached("tmux"):
        return False, "tmux not installed"
    r = subprocess.run(["tmux", "has-session", "-t", "ikaros-split"], capture_output=True)
    if r.returncode != 0:
        subprocess.run(["tmux", "new-session", "-d", "-s", "ikaros-split", "bash"], capture_output=True)
        subprocess.run(["tmux", "split-window", "-h", "-t", "ikaros-split", "bash"], capture_output=True)
    subprocess.run(["tmux", "send-keys", "-t", "ikaros-split:0.1", cmd_str, "Enter"], capture_output=True)
    return True, "Sent to 2nd terminal (tmux ikaros-split:0.1). Attach with: tmux attach -t ikaros-split"

def custom_cmds_screen(scr, st):
    pos = 0
    while True:
        cmds = load_custom_cmds()
        items = [(c["name"], "[%s] %s" % ("BUILDER" if c.get("parts") else ("TTY" if c.get("interactive") else "LOG"), c["cmd"]), True) for c in cmds]
        items += [
            ("+ Command Builder",       "Build a command with selectable slots & demo hints", True),
            ("! Run One-Off Shell",     "Run any command right now", True),
            ("Run .py / Send to 2nd Term", "Execute a .py script or send command to tmux pane 2", True),
        ]
        i = menu(scr, st, "Custom Commands & Builder", items, "Enter run/manage   q back", start=pos)
        if i is None:
            return
        pos = i
        if i == len(cmds):
            build_command_wizard(scr, st)
            continue
        if i == len(cmds) + 1:
            quick_shell_prompt(scr, st)
            continue
        if i == len(cmds) + 2:
            os.makedirs(UPLOADS_DIR, exist_ok=True)
            pys = sorted(fn for fn in os.listdir(UPLOADS_DIR) if fn.endswith(".py"))
            sub_items = [("Enter command for 2nd Terminal", "Sends to tmux ikaros-split:0.1", True)] + [
                ("Run " + fn, os.path.join(UPLOADS_DIR, fn), True) for fn in pys
            ]
            j = menu(scr, st, "Python Scripts & 2nd Terminal", sub_items)
            if j is None:
                continue
            if j == 0:
                cstr = prompt(scr, "Command for 2nd terminal: ", "")
                if cstr:
                    _, msg = send_to_second_term(cstr)
                    message(scr, st, "2nd Terminal", [msg])
            else:
                fp = os.path.join(UPLOADS_DIR, pys[j - 1])
                if confirm(scr, "Send to 2nd terminal? (No = run here)"):
                    _, msg = send_to_second_term("python3 " + shlex.quote(fp))
                    message(scr, st, "2nd Terminal", [msg])
                else:
                    run_command(scr, st, "Python: " + pys[j - 1], ["python3", fp])
            continue
        c = cmds[i]
        act = menu(scr, st, "Command: " + c["name"], [
            ("Run Now",           c["cmd"], True),
            ("Run & Save Output", "Save full output to profile logs", True),
            ("Rebuild / Edit",    "Re-open in Command Builder", True),
            ("Delete",            "Remove from custom commands", True),
        ])
        if act in (0, 1):
            run_built_command(scr, st, c, save_log=(act == 1))
        elif act == 2:
            build_command_wizard(scr, st, default_name=c["name"])
        elif act == 3 and confirm(scr, "Delete '%s'?" % c["name"]):
            cmds.pop(i)
            save_custom_cmds(cmds)


# ---------- 6. LG CREATEBOARD SHARE (BACKGROUND LAUNCHER) ----------
def _detect_x_display():
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    for sock in sorted(glob.glob("/tmp/.X11-unix/X*")):
        num = sock.rsplit("X", 1)[-1]
        if num.isdigit():
            return ":" + num
    return ":0"

def createboard_share_screen(scr, st):
    pos = 0
    while True:
        proc = BG_PROCS.get("createboard")
        running = bool(proc and proc.poll() is None)
        last_code = st.get("createboard_code", "(none)")
        items = [
            ("Launch Share in Background", "Opens https://share.lgcreateboard.com/ with code", True),
            ("Check Portal Reachability",  "Test HTTP connection to share.lgcreateboard.com", True),
            ("View Saved Code",            "Last code: " + last_code, True),
            ("Stop Background Browser",    "RUNNING (PID %d)" % proc.pid if running else "not running", running),
        ]
        i = menu(scr, st, "LG CreateBoard Share", items, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            code = prompt(scr, "Enter CreateBoard Pairing Code: ", st.get("createboard_code", ""))
            if code is None:
                continue
            code = code.strip()
            if code:
                st["createboard_code"] = code
                save_state(st)
                note_p = os.path.join(profile_dir(st["profile"]), "notes", "createboard_code.txt")
                with open(note_p, "w") as f:
                    f.write("URL: https://share.lgcreateboard.com/\nCode: %s\nTime: %s\n" % (code, time.strftime("%Y-%m-%d %H:%M:%S")))
            browser = which_cached("chromium") or which_cached("firefox")
            if not browser:
                message(scr, st, "CreateBoard Share", ["No browser (chromium/firefox) installed on Pi."])
                continue
            disp = _detect_x_display()
            env = {**os.environ, "DISPLAY": disp}
            # Copy code to X11 clipboard if xclip/xsel exists
            if code:
                for clip_cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                    if which_cached(clip_cmd[0]):
                        try:
                            subprocess.run(clip_cmd, input=code, text=True, env=env, timeout=2)
                            break
                        except Exception:
                            pass
            url = "https://share.lgcreateboard.com/"
            if "chromium" in browser:
                argv = [browser, "--no-sandbox", "--app=" + url]
            else:
                argv = [browser, url]
            logp = os.path.join(profile_dir(st["profile"]), "logs", "createboard-share.log")
            try:
                f = open(logp, "ab")
                p = subprocess.Popen(argv, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, start_new_session=True)
                BG_PROCS["createboard"] = p
                message(scr, st, "CreateBoard Share", [
                    "Launched in background! (PID %d on DISPLAY=%s)" % (p.pid, disp),
                    "URL:  " + url,
                    "Code: " + (code or "(none entered)"),
                    "",
                    "Your SSH terminal stays completely free.",
                    "Stop it anytime from 'Stop Background Browser'."
                ])
            except Exception as e:
                message(scr, st, "CreateBoard Share", ["Failed to launch:", str(e)])
        elif i == 1:
            try:
                req = urllib.request.Request("https://share.lgcreateboard.com/", headers={"User-Agent": "IKAROS/2.0"})
                with urllib.request.urlopen(req, timeout=6) as r:
                    message(scr, st, "CreateBoard Portal", ["Reachable! HTTP %d" % r.status, "Final URL: " + r.geturl()])
            except Exception as e:
                message(scr, st, "CreateBoard Portal", ["Could not reach portal:", str(e)])
        elif i == 2:
            message(scr, st, "Saved Code", ["Portal: https://share.lgcreateboard.com/", "Last Pairing Code: " + last_code])
        elif i == 3 and running:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
            BG_PROCS.pop("createboard", None)
            message(scr, st, "CreateBoard Share", ["Background browser stopped."])


# ---------- 7. DOUBLE WINDOW (TMUX SPLIT SCREEN OVER SINGLE SSH) ----------
def double_window_screen(scr, st):
    if not which_cached("tmux"):
        message(scr, st, "Double Window", ["tmux is not installed (sudo apt install tmux)."])
        return
    in_tmux = bool(os.environ.get("TMUX"))
    if not in_tmux:
        i = menu(scr, st, "Double Window (Split SSH)", [
            ("Side-by-Side (IKAROS | Shell)", "Left: IKAROS, Right: Live Shell (mouse enabled)", True),
            ("Top / Bottom (IKAROS / Shell)", "Top: IKAROS, Bottom: Live Shell (mouse enabled)", True),
            ("Attach Existing Split Session", "Reconnect to 'ikaros-split' if already running", True),
        ])
        if i is None:
            return
        _OCRU.disconnect()
        curses.endwin()
        if i == 2:
            os.execvp("tmux", ["tmux", "attach-session", "-t", "ikaros-split"])
        split_flag = "-h" if i == 0 else "-v"
        shell = os.environ.get("SHELL", "/bin/bash")
        cmd = (
            "tmux kill-session -t ikaros-split 2>/dev/null || true; "
            "tmux new-session -d -s ikaros-split 'ikaros'; "
            "tmux set-option -t ikaros-split -g mouse on; "
            "tmux set-option -t ikaros-split status-right ' [Ctrl+B Arrows: Switch | Click: Focus | Ctrl+B d: Detach] '; "
            "tmux split-window %s -t ikaros-split '%s'; "
            "tmux select-pane -t ikaros-split:0.0; "
            "exec tmux attach-session -t ikaros-split"
        ) % (split_flag, shell)
        os.execvp("bash", ["bash", "-c", cmd])
    else:
        i = menu(scr, st, "Double Window (Active Split)", [
            ("Split Right (New Shell)",  "Open a shell pane on the right", True),
            ("Split Bottom (New Shell)", "Open a shell pane underneath", True),
            ("Split Right (2nd IKAROS)", "Run a second IKAROS beside this one", True),
            ("Swap Panes",               "Swap left/right or top/bottom panes", True),
            ("Close Other Panes",        "Keep only this IKAROS pane", True),
        ])
        if i == 0:
            subprocess.run(["tmux", "split-window", "-h"], check=False)
        elif i == 1:
            subprocess.run(["tmux", "split-window", "-v"], check=False)
        elif i == 2:
            subprocess.run(["tmux", "split-window", "-h", "ikaros"], check=False)
        elif i == 3:
            subprocess.run(["tmux", "swap-pane", "-D"], check=False)
        elif i == 4:
            subprocess.run(["tmux", "kill-pane", "-a"], check=False)


# ---------- 8. CATEGORIZED TOOLS, EXTERNAL, PROFILES, MODES, SETUP, SYSTEM, POWER ----------
def _run_tool_category(scr, st, cat_name):
    cat_tools = [(c, n, t, d) for c, n, t, d in TOOLS if c == cat_name]
    pos = 0
    while True:
        items = []
        if cat_name == "Recon":
            items.append(("Nmap Save Studio", "Presets + Save .txt/.xml/.gnmap Reports", bool(which_cached("nmap"))))
        items += [(n, "%s%s" % (d, "" if which_cached(t.split()[0]) else " (missing)"), bool(which_cached(t.split()[0]))) for _, n, t, d in cat_tools]
        i = menu(scr, st, "Tools > " + cat_name, items, start=pos)
        if i is None:
            return
        pos = i
        if cat_name == "Recon":
            if i == 0:
                nmap_screen(scr, st)
                continue
            i -= 1
        _, name, tmpl, _ = cat_tools[i]
        if not which_cached(tmpl.split()[0]):
            message(scr, st, name, ["'%s' is not installed." % tmpl.split()[0]])
            continue
        target = ""
        if "{t}" in tmpl:
            target = prompt(scr, "Target for %s: " % name, CLIPBOARD.get("mac", ""))
            if not target or target.startswith("-"):
                continue
        argv = shlex.split(tmpl.format(t=shlex.quote(target)))
        log = os.path.join(profile_dir(st["profile"]), "logs", "%s-%s.log" % (time.strftime("%Y%m%d-%H%M%S"), name.lower().replace(" ", "-")))
        run_command(scr, st, name, argv, logfile=log)

def tools_screen(scr, st):
    pos = 0
    while True:
        counts = collections.Counter(c for c, _, _, _ in TOOLS)
        cats = [
            ("Wi-Fi Tools",      "Airodump 10s, Set Channel, Monitor Mode, Protect Wifi", True),
            ("Network",          "%d tools (Ping, DNS, Ports, Routes, ARP, HTTP)" % counts["Network"], True),
            ("Recon",            "Nmap Save Studio + %d recon tools (Whois, Nmap)" % counts["Recon"], True),
            ("Web",              "%d tools (WhatWeb, Nikto)" % counts["Web"], True),
            ("Password",         "%d tools (Hash Identify, John)" % counts["Password"], True),
            ("Custom / Builder", "%d saved custom commands & Command Builder" % len(load_custom_cmds()), True),
        ]
        i = menu(scr, st, "Tools (Categories)", cats, start=pos)
        if i is None:
            return
        pos = i
        if i == 0:
            wifi_screen(scr, st)
        elif i == 5:
            custom_cmds_screen(scr, st)
        else:
            _run_tool_category(scr, st, cats[i][0])

def external_screen(scr, st):
    pos = 0
    while True:
        items = [(e["name"], e["desc"] + ("" if which_cached(e["argv"][0]) else " (missing)"), bool(which_cached(e["argv"][0]))) for e in EXTERNAL]
        i = menu(scr, st, "External", items, start=pos)
        if i is None:
            return
        pos = i
        e = EXTERNAL[i]
        if not items[i][2]:
            message(scr, st, e["name"], ["Not installed. Install with:", e["install"]])
            continue
        if confirm(scr, "Run %s interactively?" % e["name"]):
            external(scr, e["argv"])

def profiles_screen(scr, st):
    while True:
        names = list_profiles()
        items = [(n + (" *" if n == st["profile"] else ""), "active" if n == st["profile"] else "switch", True) for n in names]
        items += [("+ New profile", "create isolated workspace", True), ("! Reset active", "wipe notes, loot, logs", True)]
        i = menu(scr, st, "Profiles", items)
        if i is None:
            return
        if i < len(names):
            st["profile"] = names[i]
            ensure_profile(st["profile"])
    ensure_web_auth()
            save_state(st)
        elif i == len(names):
            n = prompt(scr, "New profile name: ")
            if n and valid_name(n):
                ensure_profile(n)
                st["profile"] = n
                save_state(st)
        elif confirm(scr, "Wipe '%s'?" % st["profile"]):
            reset_profile(st["profile"])

def unit_exists(unit):
    try:
        return subprocess.run(["systemctl", "cat", unit], capture_output=True, timeout=3).returncode == 0
    except Exception:
        return False

def modes_screen(scr, st):
    while True:
        items = [(n, u + ("" if unit_exists(u) else " (not installed)"), unit_exists(u)) for n, u, _, _ in MODES]
        i = menu(scr, st, "Modes", items)
        if i is None:
            return
        if items[i][2] and confirm(scr, "Start %s?" % MODES[i][1]):
            external(scr, sudo_prefix() + ["systemctl", "start", MODES[i][1]])

def setup_screen(scr, st):
    while True:
        auto_t = st.get("auto_tornet", True)
        web_on = _web_service_active()
        items = [
            ("Web Console (Port 8080)", "ACTIVE (Login Protected)" if web_on else "Stopped — press Enter to start", web_on),
            ("Set Web Login Password",  "Change password for Flipper Web Console", True),
            ("Auto-Start TorNet: " + ("ON" if auto_t else "OFF"), "Auto-launch TorNet on IKAROS start", True),
            ("TorNet Status & IP",    "RUNNING" if _tornet_running() else "Stopped — press Enter to start", _tornet_running()),
            ("Reset USB IR Blaster",  "Power-cycle USB port via uhubctl", bool(which_cached("uhubctl"))),
            ("Refresh Hardware Cache","Re-scan USB IR & installed tools", True),
            ("Install IR/WiFi/BT Deps","python3-usb v4l-utils uhubctl tmux aircrack-ng", True),
            ("Self-Install ikaros",   "Copy to /usr/local/bin/ikaros", True),
        ]
        i = menu(scr, st, "Setup", items)
        if i is None:
            return
        if i == 0:
            if web_on:
                if confirm(scr, "Stop Web Console (port 8080)?"):
                    subprocess.run(sudo_prefix() + ["systemctl", "stop", "ikaros-ui.service"], capture_output=True)
            else:
                subprocess.run(sudo_prefix() + ["systemctl", "start", "ikaros-ui.service"], capture_output=True)
                message(scr, st, "Web Console", ["Started on port 8080 (HTTPS)!", "Open " + (" or ".join("https://%s:8080/" % ip for ip, _ in _local_ips()) or "https://localhost:8080/")])
        elif i == 1:
            pw = prompt(scr, "New Web Console password (min 4 chars): ")
            if pw and len(pw) >= 4:
                set_web_password("ikaros", pw)
                message(scr, st, "Web Password", ["Updated Web Console login password for 'ikaros'!"])
        elif i == 2:
            st["auto_tornet"] = not auto_t
            save_state(st)
            if st["auto_tornet"]:
                start_tornet_bg(st)
            else:
                stop_tornet_bg()
        elif i == 3:
            if not _tornet_running():
                start_tornet_bg(st)
            run_command(scr, st, "TorNet Status", ["tornet", "--status"])
        elif i == 4:
            _OCRU.disconnect()
            external(scr, sudo_prefix() + ["uhubctl", "-l", "1-1", "-p", "4", "-a", "cycle"])
            ocru_available(force=True)
        elif i == 5:
            clear_caches()
            ocru_available(force=True)
            message(scr, st, "Setup", ["Hardware & tool cache refreshed!"])
        elif i == 6:
            external(scr, sudo_prefix() + ["apt-get", "install", "-y", "python3-usb", "v4l-utils", "uhubctl", "tmux", "aircrack-ng"])
        else:
            external(scr, sudo_prefix() + ["sh", "-c", "cp %s /usr/local/bin/ikaros && chmod 755 /usr/local/bin/ikaros" % shlex.quote(os.path.abspath(__file__))])

def system_screen(scr, st):
    t = sys_telemetry(force=True)
    lines = [
        "IKAROS:    v" + VERSION + " (Made by Ikaros (I) and Antigravity AI)",
        "Host:      " + socket.gethostname(),
        "Kernel:    " + (os.uname().release if hasattr(os, "uname") else sys.platform),
        "CPU Temp:  " + ("%.1f C" % t["temp_c"] if t.get("temp_c") is not None else "n/a"),
        "CPU Usage: " + ("%.1f%% (load %s)" % (t["cpu_pct"], t.get("load", "-")) if "cpu_pct" in t else ("load " + t.get("load", "n/a"))),
        "RAM Usage: " + ("%d / %d MB (%d%%)" % (t["ram_used"], t["ram_total"], t["ram_pct"]) if "ram_used" in t else "n/a"),
        "IR USB:    " + ("ELKSMART 045c:0195 connected" if ocru_available(force=True) else "not detected"),
        "Wi-Fi:     " + (", ".join("%s(%s)" % (f["name"], f["type"]) for f in list_wifi_ifaces()) or "none"),
        "Split:     " + ("Inside tmux double window" if os.environ.get("TMUX") else "Single terminal"),
    ]
    try:
        up = float(open("/proc/uptime").read().split()[0])
        lines.append("Uptime:    %dh %dm" % (up // 3600, up % 3600 // 60))
    except Exception:
        pass
    d = shutil.disk_usage("/")
    lines.append("Disk /:    %d / %d GB used (%d%%)" % (d.used // 2**30, d.total // 2**30, int(100 * d.used / max(1, d.total))))
    try:
        out = subprocess.run(["ip", "-4", "-br", "addr"], capture_output=True, text=True, timeout=3).stdout
        lines += ["", "Network:"] + ["  " + l for l in out.splitlines() if l.strip()]
    except Exception:
        pass
    message(scr, st, "System", lines)

def power_screen(scr, st):
    i = menu(scr, st, "Power", [
        ("Restart",                "Reboot this device now", True),
        ("Shutdown",               "Power off this device safely", True),
        ("Wipe Loot & Flush",      "Stop captures, reset wlan1/br0 & wipe loot/", True),
        ("PANIC: Wipe & Halt Pi",  "Wipe loot/, flush radios & halt immediately", True),
        ("Cancel",                 "Return to Main Menu", True),
    ])
    if i == 0 and confirm(scr, "Restart this device now?"):
        _OCRU.disconnect()
        curses.endwin()
        subprocess.call(sudo_prefix() + ["reboot"])
        sys.exit(0)
    elif i == 1 and confirm(scr, "Shut down this device now?"):
        _OCRU.disconnect()
        curses.endwin()
        subprocess.call(sudo_prefix() + ["poweroff"])
        sys.exit(0)
    elif i == 2 and confirm(scr, "Wipe active profile loot/ & flush radios?"):
        panic_wipe(st, halt=False)
        message(scr, st, "Loot Wiped", ["Active profile loot/ wiped and radios flushed."])
    elif i == 3 and confirm(scr, "PANIC WIPE + HALT Pi immediately?"):
        _OCRU.disconnect()
        curses.endwin()
        panic_wipe(st, halt=False)
        subprocess.call(sudo_prefix() + ["poweroff"])
        sys.exit(0)

def main(scr):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_YELLOW, -1)
        curses.init_pair(2, curses.COLOR_GREEN, -1)
        curses.init_pair(3, curses.COLOR_RED, -1)
    st = load_state()
    ensure_profile(st["profile"])
    save_state(st)
    if st.get("auto_tornet", True):
        threading.Thread(target=start_tornet_bg, args=(st,), daemon=True).start()
    splash(scr)
    screens = [
        ir_screen, wifi_screen, eth_screen, bluetooth_screen, vanish_screen, nmap_screen, custom_cmds_screen,
        createboard_share_screen, double_window_screen, tools_screen, external_screen,
        profiles_screen, modes_screen, setup_screen, system_screen, power_screen,
    ]
    pos = 0
    try:
        while True:
            ir_ready = ir_ok()
            items = [
                ("Infrared",          "Record, LG CreateBoard, %d+ Controllers & .ir" % len(IR_LIBRARY) if ir_ready else "No IR hardware", ir_ready),
                ("Wi-Fi / dBm Track", "10s Scan, Connected Devices & dBm Signal Finder", bool(which_cached("airodump-ng"))),
                ("Eth Sniffer",       "Single-Port & 2-Port Inline Bridge Tap (.pcap)", bool(which_cached("tcpdump"))),
                ("Bluetooth",         "BLE & Classic Scanner + BT PAN Backup (10.43.0.1)", bool(which_cached("bluetoothctl"))),
                ("iPhone GPS (Vanish)","Lock iPhone GPS to any city/coords via USB", True),
                ("Nmap Save Studio",  "Presets + Save .txt/.xml/.gnmap Reports", bool(which_cached("nmap"))),
                ("Custom Commands",   "Word-by-Word Builder & Custom Commands (! shell)", True),
                ("CreateBoard Share", "Launch share.lgcreateboard.com in background", True),
                ("Double Window",     "Split screen over 1 SSH (tmux + mouse)", bool(which_cached("tmux"))),
                ("Tools",             "Categorized Network, Recon, Web & Wi-Fi Tools", True),
                ("External",          "Metasploit, TorNet, Hydra, Aircrack, Wireshark", True),
                ("Profiles",          "Active: " + st["profile"], True),
                ("Modes",             "Systemd targets (Desktop, Router/AP, Headless)", True),
                ("Setup",             "Web Console (8080), TorNet Auto-Start, USB IR Reset", True),
                ("System",            telemetry_bar() or "OS, RAM, Disk, IPs, Wi-Fi & IR status", True),
                ("Power",             "Restart or Shutdown device", True),
                ("Exit",              "Quit IKAROS cleanly", True),
            ]
            i = menu(scr, st, "Main Menu", items, "1-9 quick  Up/Down move  Enter select  ! shell  q exit",
                     logo=True, start=pos, icons=GLYPHS["home"])
            if i is None or i == len(screens):
                break
            pos = i
            try:
                screens[i](scr, st)
            except KeyboardInterrupt:
                pass
            except Exception as e:
                err_lines = ["An error occurred inside this screen (IKAROS stayed safe):", "", str(e)]
                err_lines += ["", "Details:"] + traceback.format_exc().splitlines()[-6:]
                message(scr, st, "Recovered Error", err_lines)
    finally:
        _OCRU.disconnect()


# ---------- 9. SIMPLE & SAFE FLIPPER ONE WEB CONSOLE (WITH LOGIN PAGE) ----------
WEB_AUTH_FILE = os.path.join(HOME, "web_auth.json")
_WEB_SESSIONS = {}
_WEB_FAILS = {}
_WEB_SNIFF = {
    "proc": None, "lines": collections.deque(maxlen=250), "pcap": None, "active": False,
    "total": 0, "proto": {}, "talkers": {}, "arp": {}, "alerts": [],
}

def _eth_reset_stats():
    _WEB_SNIFF["lines"].clear()
    _WEB_SNIFF["total"] = 0
    _WEB_SNIFF["proto"] = {"TCP": 0, "UDP": 0, "TLS": 0, "DNS": 0, "ARP": 0, "ICMP": 0}
    _WEB_SNIFF["talkers"] = {}
    _WEB_SNIFF["arp"] = {}
    _WEB_SNIFF["alerts"] = []

def _eth_analyze_line(ln):
    _WEB_SNIFF["lines"].append(ln)
    if not ln or ln.startswith(("tcpdump:", "listening on", "Scapy ")):
        return
    _WEB_SNIFF["total"] += 1
    pr = _WEB_SNIFF["proto"]
    low = ln.lower()
    if "arp" in low:
        pr["ARP"] = pr.get("ARP", 0) + 1
    if "icmp" in low:
        pr["ICMP"] = pr.get("ICMP", 0) + 1
    if "udp" in low or ".53 " in ln or ":53 " in ln:
        if ".53 " in ln or ".53:" in ln or ".5353 " in ln or "dns" in low:
            pr["DNS"] = pr.get("DNS", 0) + 1
        else:
            pr["UDP"] = pr.get("UDP", 0) + 1
    elif "tcp" in low or "flags [" in low:
        if ".443 " in ln or ".443:" in ln:
            pr["TLS"] = pr.get("TLS", 0) + 1
        pr["TCP"] = pr.get("TCP", 0) + 1
    m = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?:\.\d+)?\s*[>-]+\s*(\d{1,3}(?:\.\d{1,3}){3})", ln)
    if m:
        src = m.group(1)
        _WEB_SNIFF["talkers"][src] = _WEB_SNIFF["talkers"].get(src, 0) + 1
    if "mac changed" in low and ln not in _WEB_SNIFF["alerts"]:
        _WEB_SNIFF["alerts"].append(ln)
    am = re.search(r"who-has\s+\S+\s+tell\s+(\d{1,3}(?:\.\d{1,3}){3})|reply\s+(\d{1,3}(?:\.\d{1,3}){3})\s+is-at\s+([0-9a-f:]{17})", low)
    if am and am.group(2) and am.group(3):
        ip, mac = am.group(2), am.group(3)
        prev = _WEB_SNIFF["arp"].get(ip)
        if prev and prev != mac:
            msg = "ARP MAC changed %s (%s -> %s)" % (ip, prev, mac)
            if msg not in _WEB_SNIFF["alerts"]:
                _WEB_SNIFF["alerts"].append(msg)
        _WEB_SNIFF["arp"][ip] = mac
_WEB_TRACK = {"proc": None, "dir": None, "mac": "", "label": "", "ch": "", "peak": -999}
_WEB_NMAP = {"proc": None, "running": False, "target": "", "status": "Ready", "hosts": [], "raw": "", "saved": "", "lock": threading.Lock()}

def _guess_device_type(hostname, vendor, ports):
    s = (hostname + " " + vendor).lower()
    pnums = {int(p["port"]) for p in ports if str(p.get("port", "")).isdigit()}
    if any(k in s for k in ("cam", "cctv", "hikvision", "dahua", "reolink", "axis", "wyze", "ring", "nest", "arlo", "ezviz", "amcrest", "foscam", "shenzen", "shenzhen")) or 554 in pnums or 37777 in pnums:
        return "cam"
    if any(k in s for k in ("iphone", "ipad", "android", "galaxy", "pixel", "xiaomi", "redmi", "oneplus", "huawei", "oppo", "realme")):
        return "phone"
    if any(k in s for k in ("macbook", "laptop", "thinkpad", "xps", "zenbook", "surface")):
        return "laptop"
    if any(k in s for k in ("router", "gateway", "openwrt", "mikrotik", "ubnt", "ubiquiti", "netgear", "fritz", "linksys")):
        return "router"
    if any(k in s for k in ("desktop", "pc", "workstation", "intel", "dell", "hp", "lenovo", "asus", "apple", "microsoft")) or any(p in pnums for p in (22, 135, 445, 3389)):
        return "desktop"
    return "iot"

def _parse_nmap_xml(xml_text):
    import xml.etree.ElementTree as ET
    hosts = []
    if not xml_text.strip():
        return hosts
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return hosts
    for h in root.findall("host"):
        st = h.find("status")
        if st is not None and st.attrib.get("state") != "up":
            continue
        ip, mac, vendor = "", "", ""
        for a in h.findall("address"):
            t = a.attrib.get("addrtype", "")
            if t == "ipv4" and not ip:
                ip = a.attrib.get("addr", "")
            elif t == "mac":
                mac = a.attrib.get("addr", "")
                vendor = a.attrib.get("vendor", "") or vendor
        if not ip:
            continue
        if mac and not vendor:
            v, is_cam = lookup_oui(mac)
            vendor = v if v != "Unknown" else ""
        hn = ""
        hns = h.find("hostnames")
        if hns is not None:
            for e in hns.findall("hostname"):
                if e.attrib.get("name"):
                    hn = e.attrib["name"]
                    break
        ports = []
        ps = h.find("ports")
        if ps is not None:
            for p in ps.findall("port"):
                pst = p.find("state")
                if pst is not None and pst.attrib.get("state") != "open":
                    continue
                svc = p.find("service")
                ports.append({
                    "port": p.attrib.get("portid", ""),
                    "proto": p.attrib.get("protocol", "tcp"),
                    "service": svc.attrib.get("name", "") if svc is not None else "",
                    "product": svc.attrib.get("product", "") if svc is not None else "",
                    "version": svc.attrib.get("version", "") if svc is not None else "",
                })
        hosts.append({
            "ip": ip, "mac": mac, "hostname": hn, "vendor": vendor,
            "ports": ports, "dtype": _guess_device_type(hn, vendor, ports),
        })
    return hosts

def _nmap_worker(target, mode, out_dir):
    try:
        os.makedirs(out_dir, exist_ok=True)
        out_f = os.path.join(out_dir, "%s-web.txt" % time.strftime("%Y%m%d-%H%M%S"))
        with _WEB_NMAP["lock"]:
            _WEB_NMAP.update(running=True, target=target, status="Scanning %s..." % target, hosts=[], raw="", saved="")
        p1 = subprocess.Popen(sudo_prefix() + ["nmap", "-sn", "-T4", "-oX", "-", target],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        with _WEB_NMAP["lock"]:
            _WEB_NMAP["proc"] = p1
        xml1, err1 = p1.communicate(timeout=45)
        if not _WEB_NMAP["running"]:
            return
        hosts = _parse_nmap_xml(xml1)
        nmap_cache = _build_mac_name_map()
        from concurrent.futures import ThreadPoolExecutor
        def _enrich(h):
            if not h["hostname"]:
                hn = resolve_device_name(h["ip"], h["mac"], nmap_cache)
                if hn:
                    h["hostname"] = hn
                    h["dtype"] = _guess_device_type(hn, h["vendor"], h["ports"])
        with ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(_enrich, hosts))
        with _WEB_NMAP["lock"]:
            _WEB_NMAP["hosts"] = hosts
            _WEB_NMAP["raw"] = "%d host(s) up on %s\n" % (len(hosts), target)
        if mode != "sn" and hosts and _WEB_NMAP["running"]:
            ips = [h["ip"] for h in hosts]
            flags = ["-F", "-sV", "--version-light", "-T4", "--open"] if mode == "service" else ["-F", "-T4", "--open"]
            with _WEB_NMAP["lock"]:
                _WEB_NMAP["status"] = "Scanning ports (%d hosts)..." % len(ips)
            p2 = subprocess.Popen(sudo_prefix() + ["nmap"] + flags + ["-oX", "-", "-oN", out_f] + ips,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            with _WEB_NMAP["lock"]:
                _WEB_NMAP["proc"] = p2
            xml2, err2 = p2.communicate(timeout=120)
            if not _WEB_NMAP["running"]:
                return
            hosts2 = {h["ip"]: h for h in _parse_nmap_xml(xml2)}
            merged = []
            for h in hosts:
                h2 = hosts2.get(h["ip"])
                if h2:
                    h["ports"] = h2["ports"]
                    h["hostname"] = h["hostname"] or h2["hostname"]
                    h["mac"] = h["mac"] or h2["mac"]
                    h["vendor"] = h["vendor"] or h2["vendor"]
                    h["dtype"] = _guess_device_type(h["hostname"], h["vendor"], h["ports"])
                merged.append(h)
            raw_txt = ""
            try:
                raw_txt = open(out_f, encoding="utf-8", errors="replace").read()
            except Exception:
                raw_txt = xml2 or err2 or ""
            with _WEB_NMAP["lock"]:
                _WEB_NMAP.update(hosts=merged, raw=raw_txt, saved=out_f)
        with _WEB_NMAP["lock"]:
            if _WEB_NMAP["running"]:
                _WEB_NMAP["status"] = "Scan complete"
                _WEB_NMAP["running"] = False
            _WEB_NMAP["proc"] = None
    except Exception as e:
        with _WEB_NMAP["lock"]:
            _WEB_NMAP.update(running=False, status="Error", raw=str(e), proc=None)

def _web_service_active():
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "ikaros-ui.service"], timeout=2).returncode == 0
    except Exception:
        return False

def _hash_pw(pw, salt_hex):
    return hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1).hex()

def set_web_password(user, pw):
    os.makedirs(HOME, exist_ok=True)
    salt = secrets.token_hex(16)
    data = {"user": user, "salt": salt, "hash": _hash_pw(pw, salt)}
    with open(WEB_AUTH_FILE, "w") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(WEB_AUTH_FILE, 0o600)
    except OSError:
        pass

def ensure_web_auth():
    if os.path.isfile(WEB_AUTH_FILE):
        return
    u = os.environ.get("IKAROS_WEB_USER", "admin")
    p = os.environ.get("IKAROS_WEB_PASS") or secrets.token_urlsafe(9)
    set_web_password(u, p)
    print("[IKAROS] Initial Web Login created -> user: %s | pass: %s" % (u, p), flush=True)

def verify_web_login(user, pw):
    ensure_web_auth()
    try:
        d = json.load(open(WEB_AUTH_FILE))
        u_ok = hmac.compare_digest(str(user), str(d.get("user", "ikaros")))
        h_ok = hmac.compare_digest(_hash_pw(str(pw), d["salt"]), d["hash"])
        return u_ok and h_ok
    except Exception:
        return False

LOGIN_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IKAROS // Login</title>
<style>
*{box-sizing:border-box}html,body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:#111114;color:#f2f2f5;font:15px/1.4 system-ui,-apple-system,sans-serif;padding:16px}
.box{width:100%;max-width:340px;background:#1c1c22;border:2px solid #ff8c1a;border-radius:20px;padding:24px;
box-shadow:0 20px 50px rgba(0,0,0,.6)}
.lcd{background:#ff8c1a;color:#16100a;border-radius:10px;padding:12px;text-align:center;font-family:monospace;font-weight:800;letter-spacing:.18em;margin-bottom:16px}
input{width:100%;padding:11px 12px;margin:6px 0 12px;border-radius:10px;border:1px solid #353542;background:#101014;color:#fff;font-size:15px}
input:focus{outline:none;border-color:#ff8c1a}
button{width:100%;padding:12px;border:0;border-radius:10px;background:#ff8c1a;color:#16100a;font-weight:800;font-size:15px;cursor:pointer}
.err{color:#ff5449;font-size:13px;margin-bottom:10px;text-align:center}
</style></head><body>
<form class="box" method="POST" action="/login">
  <div class="lcd">IKAROS ONE<br><small style="font-size:10px;letter-spacing:.08em">SECURE CONSOLE</small></div>
  __ERR__
  <label style="font-size:12px;color:#9898a8">Username</label>
  <input name="user" value="ikaros" autocomplete="username" required>
  <label style="font-size:12px;color:#9898a8">Password</label>
  <input name="password" type="password" placeholder="Enter password" autocomplete="current-password" autofocus required>
  <button type="submit">Unlock Console</button>
  <div style="margin-top:12px;text-align:center;font-size:11px;color:#9898a8">Made by Ikaros (I) and Antigravity AI</div>
</form></body></html>"""

WEB_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>IKAROS ONE</title>
<style>
:root{--bg:#121216;--card:#1c1c23;--ln:#2e2e3a;--tx:#f2f2f5;--dim:#9898a8;--o:#ff8c1a;--ok:#2fd67a;--bad:#ff453a;--mono:ui-monospace,Menlo,Consolas,monospace}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.45 system-ui,-apple-system,sans-serif;padding-bottom:36px}
.top{position:sticky;top:0;z-index:20;background:#18181e;border-bottom:2px solid var(--o);padding:10px 14px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.brand{font:800 15px var(--mono);color:var(--o);letter-spacing:.14em}
.tel{font:600 12px var(--mono);color:var(--dim)}
.nav{display:flex;gap:8px;overflow-x:auto;padding:10px 14px;background:#16161b;border-bottom:1px solid var(--ln);-webkit-overflow-scrolling:touch}
.nav button{flex:none;border:1px solid var(--ln);background:var(--card);color:var(--dim);padding:8px 14px;border-radius:12px;font:700 13px var(--mono);cursor:pointer}
.nav button.on{background:var(--o);color:#16100a;border-color:var(--o)}
.wrap{max-width:980px;margin:0 auto;padding:14px}
.view{display:none}.view.on{display:block}
.card{background:var(--card);border:1px solid var(--ln);border-radius:14px;padding:14px;margin-bottom:12px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.bet{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.btn{border:0;border-radius:10px;padding:9px 14px;background:var(--o);color:#16100a;font-weight:800;cursor:pointer;font-size:13px}
.btn.sec{background:#2a2a35;color:var(--tx);border:1px solid var(--ln)}.btn.bad{background:rgba(255,69,58,.18);color:var(--bad);border:1px solid rgba(255,69,58,.4)}.btn.sm{padding:6px 10px;font-size:12px}
.btn:disabled{opacity:.45}
input,select{background:#101014;border:1px solid var(--ln);border-radius:9px;padding:8px 10px;color:#fff;font-size:13px}
.tag{font:700 11px var(--mono);padding:2px 8px;border-radius:99px;border:1px solid var(--ln);color:var(--dim)}
.tag.ok{color:var(--ok);border-color:rgba(47,214,122,.4)}.tag.cam{color:#ffd60a;border-color:rgba(255,214,10,.5);background:rgba(255,214,10,.1)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:8px;margin-top:10px}
.rbtn{padding:11px 8px;border-radius:11px;border:1px solid #3a3a48;background:#24242e;color:#fff;font-weight:700;cursor:pointer;text-align:center}
.rbtn:active{background:var(--o);color:#16100a}
pre{background:#0b0b0e;border:1px solid var(--ln);border-radius:10px;padding:10px;max-height:260px;overflow:auto;font:12px var(--mono);white-space:pre-wrap;margin:8px 0 0}
.meter{height:14px;border-radius:99px;background:#0e0e12;border:1px solid var(--ln);overflow:hidden;margin:8px 0}.meter i{display:block;height:100%;background:linear-gradient(90deg,#ff453a,#ff8c1a,#2fd67a);transition:width .3s}
.flp-bezel{background:#23232b;border:2px solid #3a3a46;border-radius:18px;padding:10px;box-shadow:0 8px 24px rgba(0,0,0,.45)}
.flp-lcd{background:#ff9119;color:#140d04;border:3px solid #111;border-radius:10px;font-family:var(--mono);overflow:hidden;box-shadow:inset 0 0 18px rgba(0,0,0,.18)}
.flp-top{display:flex;justify-content:space-between;align-items:center;padding:4px 10px;font-size:11px;font-weight:800;border-bottom:1px solid rgba(20,13,4,.28)}
.flp-hdr{display:flex;justify-content:space-between;align-items:center;gap:6px;padding:6px 10px;border-bottom:2px solid #140d04;font-size:12px;font-weight:800}
.flp-hdr .nm-title{display:flex;align-items:center;gap:6px;font-size:14px;letter-spacing:.05em}
.flp-list{max-height:320px;overflow-y:auto;padding:4px 6px}
.flp-row{display:flex;align-items:center;gap:10px;padding:7px 8px;border:2px solid transparent;border-radius:6px;cursor:pointer;border-bottom:1px solid rgba(20,13,4,.22)}
.flp-row.sel{border:2px solid #140d04;background:rgba(20,13,4,.07);border-radius:6px}
.flp-ico{width:26px;height:26px;flex:none;display:flex;align-items:center;justify-content:center}
.flp-main{flex:1;min-width:0}
.flp-name{font-weight:900;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.flp-sub{font-size:11px;font-weight:700;opacity:.88;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.flp-ports{font-size:12px;font-weight:800;white-space:nowrap}
.flp-soft{display:flex;justify-content:space-between;gap:8px;padding:6px 10px 0;border-top:1px solid rgba(20,13,4,.25)}
.flp-key{flex:1;max-width:110px;text-align:center;padding:5px 8px;border:2px solid #140d04;border-bottom:0;border-radius:8px 8px 0 0;background:rgba(255,255,255,.12);color:#140d04;font:900 12px var(--mono);cursor:pointer}
.flp-key:active{background:#140d04;color:#ff9119}
.flp-modal{padding:10px;border-top:2px solid #140d04;background:rgba(255,255,255,.16);font-size:12px}
.leds{display:flex;gap:10px;align-items:center;font:800 10px var(--mono);color:var(--dim)}
.led{display:flex;align-items:center;gap:4px}.led i{width:8px;height:8px;border-radius:50%;background:#333;display:inline-block}
.led.g i{background:#2fd67a;box-shadow:0 0 6px #2fd67a}.led.b i{background:#3898ff;box-shadow:0 0 6px #3898ff}.led.o i{background:#ff8c1a;box-shadow:0 0 6px #ff8c1a}.led.r i{background:#ff453a;box-shadow:0 0 6px #ff453a}
.flp-stats{display:flex;gap:8px;flex-wrap:wrap;padding:6px 10px;border-bottom:1px solid rgba(20,13,4,.25);font-size:11px;font-weight:800}
.toast{position:fixed;bottom:16px;right:16px;background:#1c1c23;border:1px solid var(--o);padding:10px 14px;border-radius:10px;font:600 13px var(--mono);display:none;z-index:99}.toast.on{display:block}
</style></head><body>
<div class="top">
  <div class="row">
    <span class="brand">FLIPPER // IKAROS</span>
    <div class="leds">
      <span class="led" id="led-e0"><i></i>ETH0</span>
      <span class="led" id="led-e1"><i></i>ETH1</span>
      <span class="led" id="led-wf"><i></i>WI-FI</span>
      <span class="led" id="led-lk"><i></i>LINK</span>
      <span class="led" id="led-tr"><i></i>TOR</span>
    </div>
  </div>
  <span class="tel" id="tel" style="color:var(--o)">loading...</span>
  <a href="/logout" class="btn sec sm" style="text-decoration:none">Logout</a>
</div>
<div class="nav" id="nav">
  <button class="on" data-v="wifi">Wi-Fi &amp; dBm</button>
  <button data-v="eth">Eth Sniffer</button>
  <button data-v="ir">Infrared</button>
  <button data-v="bt">Bluetooth</button>
  <button data-v="gps">iPhone GPS</button>
  <button data-v="cmd">Nmap &amp; Cmds</button>
  <button data-v="sys">System &amp; Power</button>
</div>
<div class="wrap">
  <!-- WI-FI & dBm TRACKER -->
  <section id="v-wifi" class="view on">
    <div class="card">
      <div class="bet"><b>Wi-Fi Device Finder &amp; dBm Radar</b><span class="tag" id="w-if">wlan1</span></div>
      <div class="row" style="margin-top:10px">
        <select id="w-band"><option value="abg">2.4 + 5 GHz (abg)</option><option value="bg">2.4 GHz (bg)</option><option value="a">5 GHz (a)</option></select>
        <button class="btn" id="w-scan">10s Auto Scan</button>
      </div>
      <div id="w-trk-box" style="display:none;margin-top:12px" class="flp-bezel">
        <div class="flp-lcd">
          <div class="flp-hdr"><span id="trk-lbl">dBm RADAR</span><span id="trk-dist">~--m</span></div>
          <div style="padding:8px 10px">
            <div style="font:900 22px var(--mono)" id="trk-dbm">-- dBm</div>
            <div class="meter" style="border-color:#140d04;background:rgba(20,13,4,.15)"><i id="trk-bar" style="width:0%;background:#140d04"></i></div>
            <canvas id="trk-spark" width="420" height="54" style="width:100%;height:54px;border:1px solid rgba(20,13,4,.35);border-radius:4px;background:rgba(255,255,255,.12)"></canvas>
            <div id="trk-info" style="font-size:11px;font-weight:800;margin-top:4px"></div>
          </div>
          <div class="flp-soft"><button class="flp-key" id="trk-stop">Stop Radar</button></div>
        </div>
      </div>
    </div>
    <div class="card"><b>Connected &amp; Nearby Devices (Clients → APs)</b><div id="w-clients" style="margin-top:8px;color:var(--dim)">Run a 10s scan to see nearby Wi-Fi devices and which AP they belong to.</div></div>
    <div class="card"><b>Access Points</b><div id="w-aps" style="margin-top:8px;color:var(--dim)">No scan yet.</div></div>
  </section>

  <!-- ETHERNET SNIFFER -->
  <section id="v-eth" class="view">
    <div class="card">
      <div class="bet"><b>Ethernet Sniffer &amp; Stealth Inline Bridge</b><span class="tag" id="e-br">bridge: off</span></div>
      <div class="row" style="margin-top:10px">
        <select id="e-p1"></select><select id="e-p2"></select>
        <input id="e-bpf" placeholder="Optional filter (e.g. port 80 or arp)" style="flex:1;min-width:160px">
      </div>
      <div class="row" style="margin-top:10px">
        <button class="btn" id="e-sniff">Sniff Port 1</button>
        <button class="btn sec" id="e-arp">Passive ARP Watch</button>
        <button class="btn sec" id="e-bridge">Bridge Port 1 &harr; Port 2 &amp; Sniff</button>
        <button class="btn bad" id="e-stop">Stop Sniff / Bridge</button>
      </div>
      <div class="flp-bezel" style="margin-top:12px">
        <div class="flp-lcd">
          <div class="flp-hdr"><span>ETH SNIFFER</span><span id="e-stat">Idle</span><span id="e-pkts">0 pkts</span></div>
          <div class="flp-stats" id="e-proto">TCP:0 UDP:0 ARP:0 DNS:0 ICMP:0</div>
          <div class="flp-stats" id="e-talk">Talkers: waiting...</div>
          <div class="flp-stats" id="e-alrt" style="display:none;background:rgba(20,13,4,.15)"></div>
        </div>
      </div>
      <pre id="e-out">Ready.</pre>
    </div>
  </section>

  <!-- INFRARED -->
  <section id="v-ir" class="view">
    <div class="card">
      <div class="bet"><b>Infrared Studio</b><div class="row"><button class="btn sec sm" id="ir-led">Test IR LED</button><button class="btn sm" id="ir-rec">Record (15s)</button></div></div>
      <div id="ir-rec-msg" class="tel" style="margin-top:8px"></div>
      <div id="ir-save-row" class="row" style="display:none;margin-top:8px">
        <input id="ir-nm" placeholder="Button name"><button class="btn sm" id="ir-save">Save</button>
      </div>
    </div>
    <div class="card">
      <div class="bet"><b>IR Universal Sweep (QE)</b><span class="tag" id="qe-stat">idle</span></div>
      <div class="row" style="margin-top:8px">
        <select id="qe-mode" style="flex:1;min-width:170px"></select>
        <select id="qe-proto"><option value="NEC">NEC</option><option value="Samsung">Samsung</option><option value="RC5">RC5</option><option value="Sony12">Sony12</option></select>
        <select id="qe-spd"><option value="300">Normal (300ms)</option><option value="120">Fast (120ms)</option><option value="600">Slow (600ms)</option></select>
        <input id="qe-addr" value="0x04" placeholder="Addr hex" style="width:72px">
      </div>
      <div class="row" style="margin-top:8px">
        <button class="btn sm" id="qe-go">Start Sweep</button>
        <button class="btn sec sm" id="qe-hit">Save Hit</button>
        <button class="btn bad sm" id="qe-stop">Stop</button>
        <button class="btn sec sm" id="qe-ren">Rename Cat</button>
        <button class="btn sec sm" id="qe-add">+ New Cat</button>
        <button class="btn sec sm" id="qe-rst">Reset Names</button>
      </div>
      <div class="meter"><i id="qe-bar" style="width:0%"></i></div>
      <div class="tel" id="qe-info">Ready.</div>
    </div>
    <div class="card">
      <div class="bet"><b>Saved IR &amp; Found Working Buttons</b><div class="row"><button class="btn sec sm" id="ir-exp">Export Flipper .ir</button></div></div>
      <input id="ir-saved-q" placeholder="Search saved IR buttons..." style="width:100%;margin-top:8px">
      <div class="grid" id="ir-saved"></div>
    </div>
    <div class="card">
      <div class="bet"><b>Controllers (LG CreateBoard &amp; Built-in)</b><select id="ir-ctrl"></select></div>
      <div class="row" style="margin-top:8px">
        <button class="btn sm" id="ir-find-pwr">Find Power On/Off (All)</button>
        <button class="btn sec sm" id="ir-find-ctrl">Auto-Send All (Find Working)</button>
        <button class="btn sec sm" id="ir-find-cat">Find Across Category</button>
        <button class="btn bad sm" id="ir-find-stop" style="display:none">STOP &mdash; That Worked!</button>
      </div>
      <div id="ir-find-msg" class="tel" style="margin-top:6px"></div>
      <div class="grid" id="ir-pad"></div>
    </div>
    <div class="card">
      <div class="bet"><b>Massive Flipper-IRDB (All Brands: ACs, TVs, Audio, Projectors...)</b><span class="tag ok" id="irdb-cnt">8,998+ .ir</span></div>
      <div class="row" style="margin-top:8px">
        <select id="irdb-cat"></select>
        <input id="irdb-q" placeholder="Search brand/model (e.g. Daikin, Samsung)" style="flex:1;min-width:160px">
      </div>
      <div class="row" style="margin-top:8px">
        <select id="irdb-file" style="flex:1;min-width:180px"></select>
        <button class="btn sm" id="irdb-load">Load Remote</button>
        <button class="btn sec sm" id="irdb-pwr">Find Power On/Off in Cat</button>
        <button class="btn bad sm" id="irdb-stop" style="display:none">STOP &mdash; That Worked!</button>
      </div>
      <div id="irdb-msg" class="tel" style="margin-top:6px"></div>
      <div class="grid" id="irdb-pad"></div>
    </div>
    <div class="card"><b>Flipper Sub-GHz (.sub) Library</b><div id="sub-list" style="margin-top:8px;color:var(--dim)">Drop .sub files into ~/.ikaros/sub_remotes/ or loot/sub/.</div></div>
  </section>

  <!-- BLUETOOTH -->
  <section id="v-bt" class="view">
    <div class="card">
      <div class="bet"><b>Bluetooth Scanner &amp; PAN Backup (10.43.0.1)</b><button class="btn" id="bt-scan">Scan 10s</button></div>
      <div id="bt-list" style="margin-top:10px;color:var(--dim)">Click Scan 10s to discover BLE &amp; Classic devices.</div>
    </div>
  </section>

  <!-- IPHONE GPS (VANISH) -->
  <section id="v-gps" class="view">
    <div class="card">
      <div class="bet"><b>iPhone GPS Spoofer (Vanish / USB)</b><span class="tag" id="gps-stat">idle</span></div>
      <div class="row" style="margin-top:10px">
        <input id="gps-tgt" placeholder="lat lon, preset (tokyo), or place name" style="flex:1;min-width:180px">
        <label style="display:flex;align-items:center;gap:6px;font-size:12px"><input type="checkbox" id="gps-17"> iOS 17+ Tunnel</label>
        <button class="btn" id="gps-set">Lock GPS</button>
        <button class="btn sec" id="gps-clr">Clear</button>
      </div>
      <div class="row" style="margin-top:8px">
        <button class="btn sec sm" id="gps-tun">Toggle Tunneld (iOS 17+)</button>
        <button class="btn sec sm" id="gps-doc">Doctor (Check USB)</button>
      </div>
      <div class="grid" id="gps-pre"></div>
      <pre id="gps-out">Plug in iPhone via USB, enable Developer Mode, and tap Trust.</pre>
    </div>
  </section>

  <!-- NMAP & CUSTOM COMMANDS -->
  <section id="v-cmd" class="view">
    <div class="card">
      <div class="row" style="margin-bottom:10px">
        <input id="nm-tgt" value="192.168.1.0/24" placeholder="Subnet / IP (e.g. 192.168.1.0/24)" style="flex:1;min-width:150px">
        <select id="nm-mode">
          <option value="quick">Quick Ports (-F)</option>
          <option value="service">Services (-F -sV)</option>
          <option value="sn">Hosts Only (-sn)</option>
        </select>
      </div>
      <div class="flp-bezel">
        <div class="flp-lcd">
          <div class="flp-top">
            <span>(((•))) BT/WIFI</span>
            <span id="nm-clk">--:--</span>
            <span>IKAROS ONE</span>
          </div>
          <div class="flp-hdr">
            <span class="nm-title">
              <svg width="20" height="14" viewBox="0 0 24 16" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M1 8s4-6 11-6 11 6 11 6-4 6-11 6S1 8 1 8z"/><circle cx="12" cy="8" r="3"/></svg>
              NMAP
            </span>
            <span id="nm-stat" style="flex:1;text-align:center;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">Ready</span>
            <span id="nm-cnt">0 hosts up</span>
          </div>
          <div class="flp-list" id="nm-list">
            <div style="padding:24px 10px;text-align:center;font-weight:700">Press Scan to discover hosts &amp; open ports</div>
          </div>
          <div class="flp-modal" id="nm-detail" style="display:none"></div>
          <div class="flp-soft">
            <button class="flp-key" id="nm-go">Scan</button>
            <button class="flp-key" id="nm-help">Help</button>
            <button class="flp-key" id="nm-view">View</button>
          </div>
        </div>
      </div>
      <details style="margin-top:10px">
        <summary style="cursor:pointer;color:var(--dim);font:700 12px var(--mono)">Raw Nmap Report / Saved Path</summary>
        <pre id="nm-out">Ready.</pre>
      </details>
    </div>
    <div class="card">
      <b>Terminal / Python (.py) Runner &amp; 2nd Terminal (tmux)</b>
      <div class="row" style="margin-top:8px">
        <input id="cmd-in" placeholder="e.g. python3 ~/uploads/test.py or ls -la" style="flex:1;min-width:180px">
        <button class="btn" id="cmd-run">Run Now</button>
        <button class="btn sec" id="cmd-tmux">Send to 2nd Term</button>
      </div>
      <pre id="cmd-out">Ready.</pre>
    </div>
    <div class="card">
      <div class="bet"><b>Send Files &amp; Python Scripts (~/uploads/)</b></div>
      <div class="row" style="margin-top:8px">
        <input type="file" id="up-file" style="flex:1;min-width:180px">
        <button class="btn" id="up-go">Send File to Pi</button>
      </div>
      <div id="up-list" style="margin-top:10px;color:var(--dim)">No files uploaded yet.</div>
    </div>
  </section>

  <!-- SYSTEM & POWER -->
  <section id="v-sys" class="view">
    <div class="card" id="sys-info">Loading...</div>
    <div class="card">
      <div class="bet"><b>Saved Loot &amp; Captures (All Profile Files)</b><button class="btn sec sm" id="loot-ref">Refresh</button></div>
      <div id="loot-list" style="margin-top:8px;color:var(--dim)">Loading...</div>
    </div>
    <div class="card row">
      <button class="btn sec" id="tor-tog">Toggle TorNet</button>
      <button class="btn bad" id="pwr-reb">Reboot Pi</button>
      <button class="btn bad" id="pwr-off">Shutdown Pi</button>
    </div>
    <div class="card">
      <b>Emergency / Panic Switch</b>
      <div class="tel" style="margin:6px 0 10px">Stops all captures &amp; bridge, resets wlan1 to managed mode, and wipes active profile loot/ &amp; /dev/shm buffers.</div>
      <div class="row">
        <button class="btn bad" id="pnc-wipe">Wipe Loot &amp; Flush Radios</button>
        <button class="btn bad" id="pnc-halt">PANIC: Wipe &amp; Halt Pi</button>
      </div>
    </div>
  </section>
</div>
<div class="toast" id="toast"></div>
<footer style="text-align:center;padding:12px 14px;font:600 11px var(--mono);color:var(--dim)">Made by Ikaros (I) and Antigravity AI</footer>
<script>
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
const esc=s=>String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const toast=m=>{const e=$("#toast");e.textContent=m;e.classList.add("on");clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove("on"),2500)};
async function api(p,b){const r=await fetch(p,{method:b?"POST":"GET",headers:{"Content-Type":"application/json"},body:b?JSON.stringify(b):undefined});if(r.status===401)location.href="/login";return r.json()}
$$("#nav button").forEach(b=>b.onclick=()=>{$$("#nav button").forEach(x=>x.classList.remove("on"));b.classList.add("on");$$(".view").forEach(v=>v.classList.toggle("on",v.id==="v-"+b.dataset.v))});

let S={}, lastCap=null, trkTimer=null, snfTimer=null;
function updateLeds(s){
  const e0=(s.eth||[])[0], e1=(s.eth||[])[1];
  $("#led-e0").className="led"+(e0&&e0.carrier?" g":"");
  $("#led-e1").className="led"+(e1&&e1.carrier?" g":"");
  $("#led-wf").className="led"+((s.wifi||[]).length?" b":"");
  $("#led-lk").className="led"+(s.eth_bridge?" r":((e0&&e0.carrier)||(e1&&e1.carrier)?" o":""));
  $("#led-tr").className="led"+(s.tor?" g":"");
}
async function load(){
  S=await api("/api/state");
  updateLeds(S);
  $("#tel").textContent=(S.tor?"[TOR] ":"")+S.telemetry;
  if(S.default_subnet&&!$("#nm-tgt").dataset.ed){$("#nm-tgt").value=S.default_subnet;$("#nm-tgt").dataset.ed="1";}
  $("#e-br").textContent="bridge: "+(S.eth_bridge?"ON (ikaros-br0)":"off");
  const eopts=S.eth.map(f=>`<option value="${esc(f.name)}">${esc(f.name)} (${f.carrier?"UP":"DOWN"} ${f.ip})</option>`).join("");
  if(!$("#e-p1").innerHTML) $("#e-p1").innerHTML=eopts;
  if(!$("#e-p2").innerHTML) $("#e-p2").innerHTML=eopts;
  $("#ir-ctrl").innerHTML=S.ir_controllers.map((c,i)=>`<option value="${i}">${esc(c.name)} (${c.buttons.length})</option>`).join("");
  if(S.ir_qe_cats){
    const cur=$("#qe-mode").value;
    $("#qe-mode").innerHTML=S.ir_qe_cats.map(c=>`<option value="${esc(c.id)}">${esc(c.name)} (${c.count})</option>`).join("");
    if(cur)$("#qe-mode").value=cur;
  }
  if(S.irdb_cats&&S.irdb_cats.length){
    const curc=$("#irdb-cat").value;
    $("#irdb-cat").innerHTML=S.irdb_cats.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join("");
    if(curc)$("#irdb-cat").value=curc;
    if(!$("#irdb-file").options.length) loadIrdbFiles();
  }
  renderPad();
  renderSavedIr();
  $("#sub-list").innerHTML=(S.sub_files&&S.sub_files.length)?S.sub_files.map(x=>`<div style="padding:5px 0;border-bottom:1px solid var(--ln)"><b>${esc(x.name)}</b> <span class="tag">${esc(x.freq||"?")} Hz</span> <span class="tag">${esc(x.protocol||"RAW")}</span></div>`).join(""):"No .sub files found yet. Drop .sub files into ~/.ikaros/sub_remotes/ or loot/sub/.";
  if(S.vanish){
    $("#gps-stat").textContent=S.vanish.active?("LOCKED: "+S.vanish.label):"idle";
    $("#gps-stat").className="tag"+(S.vanish.active?" ok":"");
    $("#gps-pre").innerHTML=(S.vanish.presets||[]).map(p=>`<div class="rbtn" data-gp="${esc(p)}">${esc(p)}</div>`).join("");
    $$("[data-gp]").forEach(b=>b.onclick=()=>{ $("#gps-tgt").value=b.dataset.gp; $("#gps-set").click(); });
  }
  $("#sys-info").innerHTML=`<b>${esc(S.host)}</b> &middot; IKAROS v${esc(S.version)}<br>Telemetry: <code>${esc(S.telemetry)}</code><br>TorNet: <b>${S.tor?"RUNNING":"OFF"}</b><br>Wi-Fi: <code>${esc(S.wifi.map(w=>w.name+"("+w.driver+"/"+w.type+")").join(", "))}</code>`;
}
function renderSavedIr(){
  const q=($("#ir-saved-q").value||"").trim().toLowerCase();
  const list=(S.ir_saved||[]).filter(s=>!q||s.name.toLowerCase().includes(q));
  $("#ir-saved").innerHTML=list.length?list.map(s=>`<div class="rbtn" data-irs="${esc(s.name)}"><div>${esc(s.name)}</div><small style="color:var(--dim)">${esc((s.decoded||{}).protocol||"RAW")}</small><div style="margin-top:4px"><span class="tag" data-irdel="${esc(s.name)}" style="cursor:pointer;color:var(--bad)">del</span></div></div>`).join(""):'<span style="color:var(--dim)">No saved IR buttons match.</span>';
  $$("[data-irs]").forEach(b=>b.onclick=async e=>{if(e.target.dataset.irdel)return;const r=await api("/api/ir/send_saved",{name:b.dataset.irs});toast(r.ok?"Sent!":"Failed: "+r.error)});
  $$("[data-irdel]").forEach(b=>b.onclick=async e=>{e.stopPropagation();await api("/api/ir/delete_saved",{name:b.dataset.irdel});toast("Deleted");load()});
}
$("#ir-saved-q").oninput=renderSavedIr;
async function loadLoot(){
  const r=await api("/api/loot/list");
  $("#loot-list").innerHTML=(r.files&&r.files.length)?r.files.map(f=>`<div class="bet" style="padding:5px 0;border-bottom:1px solid var(--ln)"><span><b>${esc(f.rel)}</b> <small style="color:var(--dim)">(${f.size} B)</small></span><a class="btn sec sm" style="text-decoration:none" href="/api/loot/download?rel=${encodeURIComponent(f.rel)}">Download</a></div>`).join(""):"No saved loot files in active profile yet.";
}
$("#loot-ref").onclick=loadLoot;
loadLoot();
function renderPad(){
  const c=S.ir_controllers[+$("#ir-ctrl").value||0]; if(!c)return;
  $("#ir-pad").innerHTML=c.buttons.map((b,bi)=>`<div class="rbtn" data-bi="${bi}">${esc(b.name)}</div>`).join("");
  $$("#ir-pad .rbtn").forEach(el=>el.onclick=async()=>{const r=await api("/api/ir/send_ctrl",{ci:+$("#ir-ctrl").value||0,bi:+el.dataset.bi});toast(r.ok?"Sent!":"Failed: "+r.error)});
}
$("#ir-ctrl").onchange=renderPad;
let irFindOn=false, irFindLast="", irFindCur=null;
async function runIrFind(pairs){
  if(!pairs.length)return toast("No buttons to send");
  irFindOn=true; $("#ir-find-stop").style.display="inline-block";
  for(let i=0;i<pairs.length&&irFindOn;i++){
    const [ci,bi,lbl]=pairs[i];
    irFindLast=lbl; irFindCur={ci,bi,lbl};
    $("#ir-find-msg").textContent=`Sending (${i+1}/${pairs.length}): ${lbl}`;
    await api("/api/ir/send_ctrl",{ci,bi});
    await new Promise(r=>setTimeout(r,380));
  }
  $("#ir-find-stop").style.display="none";
  if(irFindOn){$("#ir-find-msg").textContent="Finished all "+pairs.length+" buttons.";}
  irFindOn=false;
}
$("#ir-find-stop").onclick=async()=>{
  irFindOn=false;$("#ir-find-stop").style.display="none";
  $("#ir-find-msg").textContent="FOUND & SAVED: "+irFindLast;toast("Saved: "+irFindLast);
  if(irFindCur){await api("/api/ir/save_found",irFindCur);load();}
};
$("#ir-find-pwr").onclick=()=>{
  const pairs=[];
  S.ir_controllers.forEach((c,i)=>c.buttons.forEach((b,bi)=>{
    if(/\b(power|pwr|on|off|standby)\b/i.test(b.name)) pairs.push([i,bi,c.name+" -> "+b.name]);
  }));
  runIrFind(pairs);
};
$("#ir-find-ctrl").onclick=()=>{
  const ci=+$("#ir-ctrl").value||0, c=S.ir_controllers[ci]; if(!c)return;
  runIrFind(c.buttons.map((b,bi)=>[ci,bi,c.name+" -> "+b.name]));
};
$("#ir-find-cat").onclick=()=>{
  const ci=+$("#ir-ctrl").value||0, cur=S.ir_controllers[ci]; if(!cur)return;
  const pairs=[];
  S.ir_controllers.forEach((c,i)=>{if(c.cat===cur.cat)c.buttons.forEach((b,bi)=>pairs.push([i,bi,c.name+" -> "+b.name]))});
  runIrFind(pairs);
};
let irdbFindOn=false, irdbLast="", irdbCur=null;
async function loadIrdbFiles(){
  const cat=$("#irdb-cat").value; if(!cat)return;
  const r=await api("/api/irdb/files",{cat,q:$("#irdb-q").value});
  $("#irdb-file").innerHTML=(r.files||[]).map(f=>`<option value="${esc(f.rel)}">${esc(f.label)}</option>`).join("");
  $("#irdb-cnt").textContent=(r.files||[]).length+" shown";
}
$("#irdb-cat").onchange=loadIrdbFiles;
$("#irdb-q").oninput=()=>{clearTimeout($("#irdb-q")._t);$("#irdb-q")._t=setTimeout(loadIrdbFiles,250)};
$("#irdb-load").onclick=async()=>{
  const rel=$("#irdb-file").value; if(!rel)return;
  const r=await api("/api/irdb/load",{rel});
  $("#irdb-pad").innerHTML=(r.buttons||[]).map((b,bi)=>`<div class="rbtn" data-dbi="${bi}">${esc(b.name)}</div>`).join("");
  $$("[data-dbi]").forEach(el=>el.onclick=async()=>{const x=await api("/api/irdb/send_btn",{rel,bi:+el.dataset.dbi});toast(x.ok?"Sent!":"Failed: "+x.error)});
};
$("#irdb-stop").onclick=async()=>{
  irdbFindOn=false;$("#irdb-stop").style.display="none";
  $("#irdb-msg").textContent="FOUND & SAVED: "+irdbLast;toast("Saved: "+irdbLast);
  if(irdbCur){await api("/api/ir/save_found",irdbCur);load();}
};
$("#irdb-pwr").onclick=async()=>{
  const cat=$("#irdb-cat").value; if(!cat)return;
  $("#irdb-msg").textContent="Loading Power/On/Off list for "+cat+"...";
  const r=await api("/api/irdb/power_list",{cat,q:$("#irdb-q").value});
  const list=r.items||[]; if(!list.length)return toast("No Power buttons found");
  irdbFindOn=true; $("#irdb-stop").style.display="inline-block";
  for(let i=0;i<list.length&&irdbFindOn;i++){
    const it=list[i]; irdbLast=it.label+" -> "+it.btn_name; irdbCur={rel:it.rel,bi:it.bi,lbl:irdbLast};
    $("#irdb-msg").textContent=`Sending (${i+1}/${list.length}): ${irdbLast}`;
    await api("/api/irdb/send_btn",{rel:it.rel,bi:it.bi});
    await new Promise(res=>setTimeout(res,380));
  }
  $("#irdb-stop").style.display="none"; irdbFindOn=false;
};
$("#ir-led").onclick=async()=>{const r=await api("/api/ir/test_led",{});toast(r.ok?"LED Test Sent!":"Error: "+r.error)};
$("#ir-rec").onclick=async()=>{
  $("#ir-rec").disabled=true;$("#ir-rec-msg").textContent="Point remote at IR blaster & press button (15s)...";
  const r=await api("/api/ir/record",{});$("#ir-rec").disabled=false;
  if(!r.ok){$("#ir-rec-msg").textContent="Failed: "+r.error;return}
  lastCap=r.data;$("#ir-rec-msg").textContent="Captured "+r.data.length+" pulses ("+(r.decoded.protocol||"RAW")+")";
  $("#ir-save-row").style.display="flex";
};
$("#ir-save").onclick=async()=>{const n=$("#ir-nm").value.trim();if(!n||!lastCap)return;const r=await api("/api/ir/save",{name:n,data:lastCap});toast(r.ok?"Saved!":r.error);$("#ir-save-row").style.display="none";load()};
let qeTimer=null;
function pollQe(){
  clearInterval(qeTimer);
  qeTimer=setInterval(async()=>{
    const d=await api("/api/ir/sweep_poll");
    $("#qe-stat").textContent=d.running?"RUNNING":"idle";
    $("#qe-stat").className="tag"+(d.running?" ok":"");
    const pct=d.total?Math.round(d.idx*100/d.total):0;
    $("#qe-bar").style.width=pct+"%";
    $("#qe-info").textContent=`${d.proto} A:0x${d.addr.toString(16).padStart(2,"0").toUpperCase()} C:0x${d.cmd.toString(16).padStart(2,"0").toUpperCase()} (${d.idx}/${d.total})`;
    if(!d.running){clearInterval(qeTimer);qeTimer=null;}
  },400);
}
$("#qe-go").onclick=async()=>{const r=await api("/api/ir/sweep_start",{mode:$("#qe-mode").value,proto:$("#qe-proto").value,addr:$("#qe-addr").value,delay:+$("#qe-spd").value});if(r.ok){toast("IR Sweep started");pollQe()}};
$("#qe-stop").onclick=async()=>{await api("/api/ir/sweep_stop",{});toast("IR Sweep stopped")};
$("#qe-hit").onclick=async()=>{const r=await api("/api/ir/sweep_hit",{});toast(r.ok?("Saved "+r.saved):"Error");load()};
$("#qe-ren").onclick=async()=>{
  const id=$("#qe-mode").value, cur=(S.ir_qe_cats||[]).find(c=>c.id===id);
  const nn=prompt("New name for category:", cur?cur.name:id);
  if(!nn||!nn.trim())return;
  await api("/api/ir/qe_rename",{id,name:nn.trim()});
  toast("Category renamed & saved!");load();
};
$("#qe-add").onclick=async()=>{
  const nm=prompt("New category name:"); if(!nm||!nm.trim())return;
  const pairs=prompt("Hex addr:cmd pairs (comma separated):","04:08, 04:0B, 07:02");
  if(!pairs)return;
  const r=await api("/api/ir/qe_add",{name:nm.trim(),pairs});
  toast(r.ok?"Custom category saved!":(r.error||"Error"));load();
};
$("#qe-rst").onclick=async()=>{if(!confirm("Reset category names to defaults?"))return;await api("/api/ir/qe_reset",{});toast("Names reset");load()};

$("#w-scan").onclick=async()=>{
  $("#w-scan").disabled=true;$("#w-scan").textContent="Scanning (10s)...";
  const r=await api("/api/wifi/scan",{band:$("#w-band").value});
  $("#w-scan").disabled=false;$("#w-scan").textContent="10s Auto Scan";
  if(!r.ok) return toast(r.error||"Scan failed");
  $("#w-clients").innerHTML=r.clients.length?r.clients.map(c=>`
    <div class="bet" style="padding:6px 0;border-bottom:1px solid var(--ln)">
      <div><b>${esc(c.name||c.vendor||c.mac)}</b> ${c.cam?'<span class="tag cam">CAM/IoT?</span>':""} <span class="tag">${c.pwr} dBm</span><br><small style="color:var(--dim)">${esc(c.mac)} &middot; AP: ${esc(c.essid||c.bssid)} ${c.ch?"(CH "+esc(c.ch)+")":""}</small></div>
      <button class="btn sm" data-trk="${esc(c.mac)}" data-lbl="${esc(c.name||c.vendor||c.mac)}" data-ch="${esc(c.ch||"")}">Track dBm</button>
    </div>`).join(""):"No clients captured in 10s.";
  $("#w-aps").innerHTML=r.aps.length?r.aps.map(a=>`
    <div class="bet" style="padding:6px 0;border-bottom:1px solid var(--ln)">
      <div><b>${esc(a.essid)}</b> ${a.cam?'<span class="tag cam">CAM?</span>':""} <span class="tag">${a.pwr} dBm</span> <span class="tag">CH ${esc(a.ch)}</span><br><small style="color:var(--dim)">${esc(a.bssid)} &middot; ${esc(a.vendor||"")}</small></div>
      <button class="btn sec sm" data-trk="${esc(a.bssid)}" data-lbl="${esc(a.essid)}" data-ch="${esc(a.ch)}">Track dBm</button>
    </div>`).join(""):"No APs found.";
  $$("[data-trk]").forEach(b=>b.onclick=()=>startTrack(b.dataset.trk,b.dataset.lbl,b.dataset.ch||""));
};
function drawSpark(hist){
  const cv=$("#trk-spark"); if(!cv||!hist||!hist.length)return;
  const ctx=cv.getContext("2d"), w=cv.width, h=cv.height;
  ctx.clearRect(0,0,w,h);
  ctx.strokeStyle="#140d04"; ctx.lineWidth=2.4; ctx.beginPath();
  hist.forEach((v,i)=>{
    const x=hist.length>1?(i*w/(hist.length-1)):w/2;
    const y=h-Math.max(4,Math.min(h-4,((v+100)/70)*(h-8)+4));
    i===0?ctx.moveTo(x,y):ctx.lineTo(x,y);
  });
  ctx.stroke();
}
async function startTrack(mac,lbl,ch){
  await api("/api/wifi/track_start",{mac,label:lbl,ch});
  $("#w-trk-box").style.display="block";$("#trk-lbl").textContent="RADAR: "+lbl+" ("+mac+")";
  clearInterval(trkTimer);
  trkTimer=setInterval(async()=>{
    const d=await api("/api/wifi/track_poll");
    if(!d.active){clearInterval(trkTimer);return}
    $("#trk-dbm").textContent=(d.pwr>-120?d.pwr+" dBm":"-- dBm")+" · "+d.zone;
    $("#trk-dist").textContent=d.dist_m>0?("~"+d.dist_m+"m"):"--m";
    $("#trk-bar").style.width=d.pct+"%";
    drawSpark(d.hist||[]);
    $("#trk-info").textContent="Raw: "+(d.raw>-120?d.raw+" dBm":"--")+" | Peak: "+(d.peak>-120?d.peak+" dBm":"--")+" | Pkts: "+d.pkts+" ("+d.pps+"/s) | Age: "+(d.age>=0?d.age+"s":"-")+" | CH: "+(ch||"auto");
  },250);
}
$("#trk-stop").onclick=async()=>{clearInterval(trkTimer);await api("/api/wifi/track_stop",{});$("#w-trk-box").style.display="none"};

async function pollSniff(){
  clearInterval(snfTimer);
  snfTimer=setInterval(async()=>{
    const d=await api("/api/eth/poll");
    $("#e-stat").textContent=d.active?"CAPTURING":"Stopped";
    if(d.stats){
      $("#e-pkts").textContent=d.stats.total+" pkts";
      const p=d.stats.proto||{};
      $("#e-proto").textContent=`TCP:${p.TCP||0}  UDP:${p.UDP||0}  TLS:${p.TLS||0}  DNS:${p.DNS||0}  ARP:${p.ARP||0}  ICMP:${p.ICMP||0}`;
      $("#e-talk").textContent="Talkers: "+((d.stats.talkers||[]).join(" | ")||"listening...");
      if(d.stats.alerts&&d.stats.alerts.length){$("#e-alrt").style.display="flex";$("#e-alrt").textContent="ALERT: "+d.stats.alerts.join(" ; ");}
      else{$("#e-alrt").style.display="none";}
    }
    $("#e-out").textContent=d.lines.join("\n")||"Listening...";
    $("#e-out").scrollTop=1e9;
    if(!d.active)clearInterval(snfTimer);
  },700);
}
$("#e-sniff").onclick=async()=>{const r=await api("/api/eth/sniff",{iface:$("#e-p1").value,bpf:$("#e-bpf").value});toast(r.ok?"Sniffing "+$("#e-p1").value:r.error);if(r.ok)pollSniff()};
$("#e-arp").onclick=async()=>{const r=await api("/api/eth/arp",{iface:$("#e-p1").value});toast(r.ok?"ARP Watch on "+$("#e-p1").value:r.error);if(r.ok)pollSniff()};
$("#e-bridge").onclick=async()=>{const r=await api("/api/eth/bridge",{p1:$("#e-p1").value,p2:$("#e-p2").value});toast(r.ok?"Bridge Tap Active!":r.error);if(r.ok){load();pollSniff()}};
$("#e-stop").onclick=async()=>{clearInterval(snfTimer);await api("/api/eth/stop",{});toast("Stopped");load()};

$("#bt-scan").onclick=async()=>{
  $("#bt-scan").disabled=true;$("#bt-scan").textContent="Scanning...";
  const r=await api("/api/bt/scan",{});$("#bt-scan").disabled=false;$("#bt-scan").textContent="Scan 10s";
  $("#bt-list").innerHTML=r.devices.length?r.devices.map(d=>`<div style="padding:5px 0;border-bottom:1px solid var(--ln)"><b>${esc(d.name)}</b> <code>${esc(d.mac)}</code></div>`).join(""):"No devices found.";
};
const NM_ICONS={
  phone:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="6" y="2" width="12" height="20" rx="2"/><line x1="11" y1="18" x2="13" y2="18"/></svg>',
  cam:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="7" width="18" height="10" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M8 7V5h8v2"/></svg>',
  laptop:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="4" y="4" width="16" height="11" rx="1.5"/><path d="M2 18h20"/></svg>',
  desktop:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/></svg>',
  router:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 13V6M17 13V8M7 16h2M12 16h2"/></svg>',
  iot:'<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="5" y="5" width="14" height="14" rx="3"/><circle cx="12" cy="12" r="3"/></svg>'
};
let nmState={running:false,hosts:[],sel:0,showDetail:false,showHelp:false}, nmTimer=null;
function nmClock(){const d=new Date();$("#nm-clk").textContent=String(d.getHours()).padStart(2,"0")+":"+String(d.getMinutes()).padStart(2,"0")}
nmClock();setInterval(nmClock,15000);
function renderNmap(d){
  nmState.running=!!d.running;
  if(d.hosts)nmState.hosts=d.hosts;
  if(nmState.sel>=nmState.hosts.length)nmState.sel=Math.max(0,nmState.hosts.length-1);
  $("#nm-go").textContent=nmState.running?"Stop":"Scan";
  $("#nm-stat").textContent=d.status||"Ready";
  $("#nm-cnt").textContent=nmState.hosts.length+" host"+(nmState.hosts.length===1?"":"s")+" up";
  if(d.raw)$("#nm-out").textContent=d.raw+(d.saved?"\n\nSaved: "+d.saved:"");
  const list=$("#nm-list");
  if(!nmState.hosts.length){
    list.innerHTML=`<div style="padding:24px 10px;text-align:center;font-weight:700">${nmState.running?"Discovering hosts on "+esc(d.target||"")+"...":"Press Scan to discover hosts & open ports"}</div>`;
  }else{
    list.innerHTML=nmState.hosts.map((h,i)=>{
      const name=h.hostname||h.ip;
      const sub=[h.ip,h.vendor].filter(Boolean).join("  ");
      const nports=(h.ports||[]).length;
      return `<div class="flp-row ${i===nmState.sel?"sel":""}" data-nmi="${i}">
        <div class="flp-ico">${NM_ICONS[h.dtype]||NM_ICONS.iot}</div>
        <div class="flp-main">
          <div class="flp-name">${esc(name)}</div>
          <div class="flp-sub">${esc(sub)}</div>
        </div>
        <div class="flp-ports">Ports: ${nports} open</div>
      </div>`;
    }).join("");
    $$("[data-nmi]").forEach(el=>{
      el.onclick=()=>{
        const idx=+el.dataset.nmi;
        if(nmState.sel===idx)nmState.showDetail=!nmState.showDetail;
        else{nmState.sel=idx;nmState.showDetail=true;}
        nmState.showHelp=false;
        renderNmap(d);
      };
    });
  }
  const box=$("#nm-detail");
  if(nmState.showHelp){
    box.style.display="block";
    box.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><b>NMAP HELP</b><button class="flp-key" style="flex:0;padding:2px 8px;border:1px solid #140d04;border-radius:5px" onclick="nmState.showHelp=false;renderNmap(nmState)">X</button></div>
      <div>• Tap a row to select, tap <b>View</b> for open ports &amp; services.</div>
      <div>• Modes: <b>-F</b> (fast top ports), <b>-F -sV</b> (service versions), <b>-sn</b> (ping/ARP sweep).</div>
      <div>• Default targets: <code>192.168.2.0/24</code> (LAN) or <code>10.42.0.0/24</code> (Hotspot).</div>`;
  }else if(nmState.showDetail&&nmState.hosts[nmState.sel]){
    const h=nmState.hosts[nmState.sel];
    const ports=(h.ports||[]).map(p=>`<div style="padding:2px 0;border-bottom:1px dashed rgba(20,13,4,.25)"><b>${esc(p.port)}/${esc(p.proto)}</b> ${esc(p.service||"")} ${esc(p.product||"")} ${esc(p.version||"")}</div>`).join("")||"<div>No open ports found (or still scanning).</div>";
    box.style.display="block";
    box.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
      <b>${esc(h.hostname||h.ip)}</b>
      <div style="display:flex;gap:6px">
        <button class="flp-key" style="flex:0;padding:2px 8px;border:1px solid #140d04;border-radius:5px" id="nm-deep">Deep -sV</button>
        <button class="flp-key" style="flex:0;padding:2px 8px;border:1px solid #140d04;border-radius:5px" id="nm-close">X</button>
      </div>
    </div>
    <div>IP: <b>${esc(h.ip)}</b> | MAC: <b>${esc(h.mac||"n/a")}</b></div>
    <div style="margin-bottom:6px">Vendor: <b>${esc(h.vendor||"Unknown")}</b> | Type: <b>${esc(h.dtype)}</b></div>
    <div style="max-height:130px;overflow:auto">${ports}</div>`;
    $("#nm-close").onclick=()=>{nmState.showDetail=false;renderNmap(nmState)};
    $("#nm-deep").onclick=async()=>{nmState.showDetail=false;await startNmap(h.ip,"service")};
  }else{
    box.style.display="none";
  }
}
async function pollNmap(){
  const d=await api("/api/nmap/poll");
  renderNmap(d);
  if(!d.running&&nmTimer){clearInterval(nmTimer);nmTimer=null;}
}
async function startNmap(tgt,mode){
  nmState.showHelp=false;nmState.showDetail=false;
  const r=await api("/api/nmap/start",{target:tgt,mode:mode});
  if(r.error){toast(r.error);return;}
  clearInterval(nmTimer);
  await pollNmap();
  nmTimer=setInterval(pollNmap,1000);
}
$("#nm-go").onclick=async()=>{
  if(nmState.running){
    await api("/api/nmap/stop",{});
    toast("Nmap stopped");
    pollNmap();
  }else{
    await startNmap($("#nm-tgt").value,$("#nm-mode").value);
  }
};
$("#nm-help").onclick=()=>{nmState.showHelp=!nmState.showHelp;nmState.showDetail=false;renderNmap(nmState)};
$("#nm-view").onclick=()=>{if(!nmState.hosts.length){toast("No host selected");return;}nmState.showDetail=!nmState.showDetail;nmState.showHelp=false;renderNmap(nmState)};
pollNmap();
$("#tor-tog").onclick=async()=>{const r=await api("/api/tor_toggle",{});toast("TorNet: "+(r.running?"ON":"OFF"));load()};
$("#pwr-reb").onclick=()=>confirm("Reboot Pi now?")&&api("/api/power",{action:"reboot"});
$("#pwr-off").onclick=()=>confirm("Shutdown Pi now?")&&api("/api/power",{action:"poweroff"});
$("#ir-exp").onclick=async()=>{const r=await api("/api/ir/export",{});toast(r.ok?"Exported: "+r.path:(r.error||"Nothing to export"))};
$("#pnc-wipe").onclick=async()=>{if(!confirm("Wipe ALL loot in active profile and flush radios?"))return;const r=await api("/api/panic",{halt:false});toast(r.ok?"Loot wiped & radios flushed":"Error");load()};
$("#pnc-halt").onclick=async()=>{if(!confirm("PANIC WIPE + HALT Pi immediately?"))return;await api("/api/panic",{halt:true});toast("Wiping & halting...")};
$("#gps-set").onclick=async()=>{const t=$("#gps-tgt").value.trim();if(!t)return toast("Enter target or preset");$("#gps-out").textContent="Locking GPS...";const r=await api("/api/vanish/set",{target:t,ios17:$("#gps-17").checked});$("#gps-out").textContent=r.msg||r.error||"Done";toast(r.ok?"GPS Locked!":"Failed");load()};
$("#gps-clr").onclick=async()=>{const r=await api("/api/vanish/clear",{ios17:$("#gps-17").checked});$("#gps-out").textContent=r.msg||"Cleared";toast("Real GPS restored");load()};
$("#gps-tun").onclick=async()=>{const r=await api("/api/vanish/tunnel",{});$("#gps-out").textContent=r.msg||"Done";toast(r.msg||"Toggled")};
$("#gps-doc").onclick=async()=>{$("#gps-out").textContent="Checking iPhone USB...";const r=await api("/api/vanish/doctor",{});$("#gps-out").textContent=(r.lines||[]).join("\n")};
$("#cmd-run").onclick=async()=>{const c=$("#cmd-in").value.trim();if(!c)return toast("Enter a command");$("#cmd-out").textContent="Running...";const r=await api("/api/cmd/run",{cmd:c,tmux:false});$("#cmd-out").textContent=r.output||r.error||"(no output)"};
$("#cmd-tmux").onclick=async()=>{const c=$("#cmd-in").value.trim();if(!c)return toast("Enter a command");const r=await api("/api/cmd/run",{cmd:c,tmux:true});$("#cmd-out").textContent=r.msg||r.error||"Sent";toast(r.ok?"Sent to 2nd Terminal":"Failed")};
async function loadFiles(){
  const r=await api("/api/files/list");
  $("#up-list").innerHTML=(r.files&&r.files.length)?r.files.map(f=>`<div class="bet" style="padding:5px 0;border-bottom:1px solid var(--ln)"><span><b>${esc(f.name)}</b> <small style="color:var(--dim)">(${f.size} B)</small></span><span class="row">${f.name.endsWith(".py")?`<button class="btn sm" data-py="${esc(f.name)}">Run .py</button>`:""}<a class="btn sec sm" style="text-decoration:none" href="/api/files/download?name=${encodeURIComponent(f.name)}">Get</a><button class="btn bad sm" data-fdel="${esc(f.name)}">Del</button></span></div>`).join(""):"No uploaded files yet.";
  $$("[data-py]").forEach(b=>b.onclick=()=>{ $("#cmd-in").value="python3 "+JSON.stringify(r.dir+"/"+b.dataset.py); $("#cmd-run").click(); });
  $$("[data-fdel]").forEach(b=>b.onclick=async()=>{ await api("/api/files/delete",{name:b.dataset.fdel}); loadFiles(); });
}
$("#up-go").onclick=()=>{
  const f=$("#up-file").files[0]; if(!f)return toast("Pick a file first");
  const rd=new FileReader();
  rd.onload=async()=>{
    const b64=String(rd.result).split(",")[1]||"";
    const r=await api("/api/files/upload",{name:f.name,data:b64});
    toast(r.ok?("Uploaded "+f.name):(r.error||"Upload failed"));
    loadFiles();
  };
  rd.readAsDataURL(f);
};
loadFiles();
load();setInterval(()=>{if(!document.hidden)api("/api/state").then(s=>{updateLeds(s);$("#tel").textContent=(s.tor?"[TOR] ":"")+s.telemetry})},4000);
</script></body></html>"""

def panic_wipe(st, halt=False):
    """Stop active captures/bridge, restore wlan1 from monitor mode, wipe active profile loot/ & /dev/shm buffers."""
    if _WEB_TRACK.get("trk"):
        _WEB_TRACK["trk"].stop()
        _WEB_TRACK["trk"] = None
    for d in (_WEB_SNIFF, _WEB_TRACK):
        if d.get("proc"):
            try:
                os.killpg(os.getpgid(d["proc"].pid), signal.SIGTERM)
            except Exception:
                pass
            d["proc"] = None
    _WEB_SNIFF["active"] = False
    with _WEB_NMAP["lock"]:
        if _WEB_NMAP.get("proc"):
            try:
                os.killpg(os.getpgid(_WEB_NMAP["proc"].pid), signal.SIGTERM)
            except Exception:
                pass
            _WEB_NMAP["proc"] = None
        _WEB_NMAP["running"] = False
    eth_bridge_stop()
    vanish_stop()
    try:
        for w in list_wifi_ifaces():
            if w.get("type") == "monitor":
                set_monitor_mode(w["name"], False)
    except Exception:
        pass
    loot_d = os.path.join(profile_dir(st["profile"]), "loot")
    if os.path.isdir(loot_d):
        for root, _, files in os.walk(loot_d):
            for fn in files:
                fp = os.path.join(root, fn)
                try:
                    sz = os.path.getsize(fp)
                    if sz <= 2 * 1024 * 1024:
                        with open(fp, "wb") as f:
                            f.write(b"\x00" * sz)
                    os.remove(fp)
                except OSError:
                    pass
        shutil.rmtree(loot_d, ignore_errors=True)
        ensure_profile(st["profile"])
    for fn in os.listdir(_shm_dir()):
        if fn.startswith("ikaros-"):
            p = os.path.join(_shm_dir(), fn)
            shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else (os.remove(p) if os.path.exists(p) else None)
    if halt:
        threading.Timer(0.8, lambda: subprocess.call(sudo_prefix() + ["poweroff"])).start()
    return True

class WebHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _sid(self):
        c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return c["ikaros_sid"].value if "ikaros_sid" in c else ""

    def _authed(self):
        sid = self._sid()
        exp = _WEB_SESSIONS.get(sid)
        if exp and time.monotonic() < exp:
            _WEB_SESSIONS[sid] = time.monotonic() + 7200
            return True
        _WEB_SESSIONS.pop(sid, None)
        return False

    def _send(self, code, obj, ctype="application/json", cookie=None):
        data = obj.encode("utf-8") if isinstance(obj, str) else json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/login":
            return self._send(200, LOGIN_HTML.replace("__ERR__", ""), "text/html")
        if u.path == "/logout":
            _WEB_SESSIONS.pop(self._sid(), None)
            self.send_response(302)
            self.send_header("Set-Cookie", "ikaros_sid=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
            self.send_header("Location", "/login")
            return self.end_headers()
        if not self._authed():
            if u.path.startswith("/api/"):
                return self._send(401, {"error": "unauthorized"})
            self.send_response(302)
            self.send_header("Location", "/login")
            return self.end_headers()
        if u.path == "/":
            return self._send(200, WEB_HTML, "text/html")
        st = self.server.st
        if u.path == "/api/state":
            ctrls = []
            for c in list_custom_ir_controllers() + IR_LIBRARY:
                btns = []
                for b in c["buttons"]:
                    if isinstance(b, tuple):
                        btns.append({"name": b[0], "protocol": b[1], "address": b[2], "command": b[3]})
                    else:
                        btns.append(b)
                ctrls.append({"name": c["name"], "cat": c.get("cat", "IR"), "buttons": btns})
            saved = [{"name": s["name"], "decoded": s.get("decoded")} for s in list_signals(st, "ir")]
            return self._send(200, {
                "version": VERSION, "host": socket.gethostname(), "telemetry": telemetry_bar(),
                "tor": _tornet_running(), "wifi": list_wifi_ifaces(), "eth": eth_list_ifaces(),
                "eth_bridge": eth_bridge_active(), "ir_controllers": ctrls, "ir_saved": saved,
                "sub_files": list_sub_files(st),
                "ir_qe_cats": _ir_qe_categories(),
                "irdb_cats": _irdb_categories(),
                "default_subnet": _default_subnet(),
                "vanish": {"active": _VANISH["active"], "label": _VANISH["label"], "presets": list(VANISH_PRESETS.keys())},
            })
        if u.path == "/api/wifi/track_poll":
            trk = _WEB_TRACK.get("trk")
            if not trk or not trk.running:
                return self._send(200, {"active": False})
            return self._send(200, trk.snapshot())
        if u.path == "/api/eth/poll":
            top = sorted(_WEB_SNIFF["talkers"].items(), key=lambda x: x[1], reverse=True)[:5]
            return self._send(200, {
                "active": _WEB_SNIFF["active"], "lines": list(_WEB_SNIFF["lines"]),
                "stats": {
                    "total": _WEB_SNIFF["total"],
                    "proto": _WEB_SNIFF["proto"],
                    "talkers": ["%s (%d)" % (ip, c) for ip, c in top],
                    "alerts": _WEB_SNIFF["alerts"][-3:],
                },
            })
        if u.path == "/api/files/list":
            os.makedirs(UPLOADS_DIR, exist_ok=True)
            files = [{"name": fn, "size": os.path.getsize(os.path.join(UPLOADS_DIR, fn))}
                     for fn in sorted(os.listdir(UPLOADS_DIR)) if os.path.isfile(os.path.join(UPLOADS_DIR, fn))]
            return self._send(200, {"dir": UPLOADS_DIR, "files": files})
        if u.path == "/api/files/download":
            qs = urllib.parse.parse_qs(u.query)
            fn = os.path.basename(qs.get("name", [""])[0])
            fp = os.path.join(UPLOADS_DIR, fn)
            if not fn or not os.path.isfile(fp):
                return self._send(404, {"error": "not found"})
            data = open(fp, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % fn.replace('"', ""))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if u.path == "/api/loot/list":
            loot_root = os.path.join(profile_dir(st["profile"]), "loot")
            out = []
            for root, _, files in sorted(os.walk(loot_root)) if os.path.isdir(loot_root) else []:
                for fn in sorted(files):
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, loot_root).replace("\\", "/")
                    out.append({"rel": rel, "size": os.path.getsize(fp)})
            return self._send(200, {"files": out})
        if u.path == "/api/loot/download":
            loot_root = os.path.abspath(os.path.join(profile_dir(st["profile"]), "loot"))
            qs = urllib.parse.parse_qs(u.query)
            rel = str(qs.get("rel", [""])[0]).lstrip("/\\")
            fp = os.path.abspath(os.path.join(loot_root, rel))
            if not rel or not fp.startswith(loot_root + os.sep) or not os.path.isfile(fp):
                return self._send(404, {"error": "not found"})
            data = open(fp, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(fp).replace('"', ""))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if u.path == "/api/nmap/poll":
            with _WEB_NMAP["lock"]:
                return self._send(200, {
                    "running": _WEB_NMAP["running"], "target": _WEB_NMAP["target"],
                    "status": _WEB_NMAP["status"], "hosts": _WEB_NMAP["hosts"],
                    "raw": _WEB_NMAP["raw"], "saved": _WEB_NMAP["saved"],
                })
        if u.path == "/api/ir/sweep_poll":
            with _IR_QE["lock"]:
                return self._send(200, {
                    "running": _IR_QE["running"], "mode": _IR_QE["mode"], "proto": _IR_QE["proto"],
                    "idx": _IR_QE["idx"], "total": _IR_QE["total"], "addr": _IR_QE["addr"], "cmd": _IR_QE["cmd"],
                })
        self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        n = min(25000000, int(self.headers.get("Content-Length", "0") or 0))
        raw = self.rfile.read(n)
        if u.path == "/login":
            ip = self.client_address[0]
            fails, until = _WEB_FAILS.get(ip, (0, 0.0))
            if time.monotonic() < until:
                return self._send(429, LOGIN_HTML.replace("__ERR__", '<div class="err">Too many tries. Wait 30s.</div>'), "text/html")
            form = urllib.parse.parse_qs(raw.decode("utf-8", errors="replace"))
            user, pw = form.get("user", [""])[0], form.get("password", [""])[0]
            if verify_web_login(user, pw):
                _WEB_FAILS.pop(ip, None)
                sid = secrets.token_urlsafe(24)
                _WEB_SESSIONS[sid] = time.monotonic() + 7200
                self.send_response(302)
                sec = "; Secure" if getattr(self.server, "tls", False) else ""
                self.send_header("Set-Cookie", "ikaros_sid=%s; Path=/; HttpOnly; SameSite=Strict%s" % (sid, sec))
                self.send_header("Location", "/")
                return self.end_headers()
            fails += 1
            _WEB_FAILS[ip] = (fails, time.monotonic() + 30 if fails >= 5 else 0.0)
            return self._send(403, LOGIN_HTML.replace("__ERR__", '<div class="err">Invalid credentials</div>'), "text/html")
        if not self._authed():
            return self._send(401, {"error": "unauthorized"})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        st = self.server.st
        cfg = radio_cfg(st)
        if u.path == "/api/ir/test_led":
            p, f = encode_ir_protocol("NEC", 0x04, 0x08)
            ok, err, _ = ir_send(p, cfg, carrier=f, repeats=3)
            return self._send(200, {"ok": ok, "error": err})
        if u.path == "/api/ir/record":
            p, err = ir_listen(cfg, timeout=15)
            return self._send(200, {"ok": not err, "data": p, "decoded": decode_ir(p) if p else None, "error": err})
        if u.path == "/api/ir/save":
            ok, err = save_signal(st, "ir", str(body.get("name", "")), body.get("data"), {"remote": "Web_Saved"})
            return self._send(200, {"ok": ok, "error": err})
        if u.path == "/api/ir/delete_saved":
            return self._send(200, {"ok": delete_signal(st, str(body.get("name", "")))})
        if u.path == "/api/ir/save_found":
            if body.get("rel"):
                fp = _irdb_safe_path(body["rel"])
                if not fp:
                    return self._send(200, {"ok": False})
                c = parse_flipper_ir_file(fp)
                b = c["buttons"][int(body.get("bi", 0))]
                rem = c["name"]
            else:
                all_c = list_custom_ir_controllers() + IR_LIBRARY
                c = all_c[int(body.get("ci", 0))]
                b = c["buttons"][int(body.get("bi", 0))]
                rem = c["name"]
            if isinstance(b, tuple):
                bname = b[0]
                p, f = encode_ir_protocol(b[1], b[2], b[3])
            elif b.get("type") == "raw":
                bname = b["name"]
                p, f = b["data"], b.get("carrier", 38000)
            else:
                bname = b["name"]
                p, f = encode_ir_protocol(b["protocol"], b["address"], b["command"])
            sname = re.sub(r"[^A-Za-z0-9_.-]+", "_", "%s_%s" % (rem, bname))[:38].strip("_") or "Found_IR"
            ok, err = save_signal(st, "ir", sname, p, {"remote": rem, "carrier_hz": f, "decoded": decode_ir(p, f)})
            return self._send(200, {"ok": ok, "name": sname, "error": err})
        if u.path == "/api/ir/send_saved":
            rec = next((s for s in list_signals(st, "ir") if s["name"] == body.get("name")), None)
            if not rec:
                return self._send(404, {"ok": False, "error": "not found"})
            ok, err, _ = ir_send(rec["data"], cfg, carrier=rec.get("carrier_hz", 38000))
            return self._send(200, {"ok": ok, "error": err})
        if u.path == "/api/ir/send_ctrl":
            ctrls = list_custom_ir_controllers() + IR_LIBRARY
            c = ctrls[int(body.get("ci", 0))]
            b = c["buttons"][int(body.get("bi", 0))]
            if isinstance(b, tuple):
                p, f = encode_ir_protocol(b[1], b[2], b[3])
            elif b.get("type") == "raw":
                p, f = b["data"], b.get("carrier", 38000)
            else:
                p, f = encode_ir_protocol(b["protocol"], b["address"], b["command"])
            ok, err, _ = ir_send(p, cfg, carrier=f)
            return self._send(200, {"ok": ok, "error": err})
        if u.path == "/api/wifi/scan":
            usb_if = next((f["name"] for f in list_wifi_ifaces() if f["mon_ok"]), None)
            if not usb_if:
                return self._send(200, {"ok": False, "error": "No monitor-capable USB Wi-Fi found"})
            aps, clients, err = scan_wifi_full(usb_if, band=body.get("band", "abg"), seconds=10)
            return self._send(200, {"ok": True, "aps": aps, "clients": clients, "error": err})
        if u.path == "/api/wifi/track_start":
            if _WEB_TRACK.get("trk"):
                _WEB_TRACK["trk"].stop()
            usb_if = next((f["name"] for f in list_wifi_ifaces() if f["mon_ok"]), None)
            if not usb_if:
                return self._send(200, {"ok": False, "error": "No USB Wi-Fi"})
            trk = DbmTracker(usb_if, str(body.get("mac", "")), str(body.get("ch", "")))
            trk.start()
            _WEB_TRACK["trk"] = trk
            return self._send(200, {"ok": True})
        if u.path == "/api/wifi/track_stop":
            if _WEB_TRACK.get("trk"):
                _WEB_TRACK["trk"].stop()
                _WEB_TRACK["trk"] = None
            return self._send(200, {"ok": True})
        if u.path == "/api/eth/arp":
            if _WEB_SNIFF["proc"]:
                try:
                    os.killpg(os.getpgid(_WEB_SNIFF["proc"].pid), signal.SIGTERM)
                except Exception:
                    pass
            ifn = str(body.get("iface", "eth0"))
            argv = sudo_prefix() + [sys.executable, os.path.abspath(__file__), "--ethsniff", "arp", ifn]
            p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
            _WEB_SNIFF.update(proc=p, pcap=None, shm_pcap=None, active=True)
            _eth_reset_stats()
            def _pump_arp():
                for ln in p.stdout:
                    _eth_analyze_line(ln.rstrip("\n"))
                _WEB_SNIFF["active"] = False
            threading.Thread(target=_pump_arp, daemon=True).start()
            return self._send(200, {"ok": True})
        if u.path in ("/api/eth/sniff", "/api/eth/bridge"):
            if _WEB_SNIFF["proc"]:
                try:
                    os.killpg(os.getpgid(_WEB_SNIFF["proc"].pid), signal.SIGTERM)
                except Exception:
                    pass
            if u.path == "/api/eth/bridge":
                ok, msg = eth_bridge_start(str(body.get("p1", "")), str(body.get("p2", "")))
                if not ok:
                    return self._send(200, {"ok": False, "error": msg})
                ifn, bpf = "ikaros-br0", ""
            else:
                ifn, bpf = str(body.get("iface", "eth0")), str(body.get("bpf", ""))
            fn = "%s-%s.pcap" % (time.strftime("%Y%m%d-%H%M%S"), ifn)
            shm_pcap = os.path.join(_shm_dir(), "ikaros-" + fn)
            pcap = os.path.join(profile_dir(st["profile"]), "loot", "eth", fn)
            os.makedirs(os.path.dirname(pcap), exist_ok=True)
            argv = sudo_prefix() + ["tcpdump", "-i", ifn, "-nn", "-l", "-U", "--print", "-w", shm_pcap] + (shlex.split(bpf) if bpf else [])
            p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
            _WEB_SNIFF.update(proc=p, pcap=pcap, shm_pcap=shm_pcap, active=True)
            _eth_reset_stats()
            def _pump():
                for ln in p.stdout:
                    _eth_analyze_line(ln.rstrip("\n"))
                _WEB_SNIFF["active"] = False
            threading.Thread(target=_pump, daemon=True).start()
            return self._send(200, {"ok": True, "pcap": pcap})
        if u.path == "/api/eth/stop":
            if _WEB_SNIFF["proc"]:
                try:
                    os.killpg(os.getpgid(_WEB_SNIFF["proc"].pid), signal.SIGTERM)
                    _WEB_SNIFF["proc"].wait(timeout=3)
                except Exception:
                    pass
                _WEB_SNIFF["proc"] = None
            _WEB_SNIFF["active"] = False
            if _WEB_SNIFF.get("shm_pcap") and os.path.isfile(_WEB_SNIFF["shm_pcap"]) and _WEB_SNIFF.get("pcap"):
                try:
                    os.makedirs(os.path.dirname(_WEB_SNIFF["pcap"]), exist_ok=True)
                    shutil.move(_WEB_SNIFF["shm_pcap"], _WEB_SNIFF["pcap"])
                except Exception:
                    pass
            _WEB_SNIFF["shm_pcap"] = None
            eth_bridge_stop()
            return self._send(200, {"ok": True, "pcap": _WEB_SNIFF.get("pcap")})
        if u.path == "/api/bt/scan":
            subprocess.run(["bluetoothctl", "--timeout", "10", "scan", "on"], capture_output=True, timeout=14)
            out = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True, timeout=5).stdout
            devs = []
            for l in out.splitlines():
                m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s*(.*)", l.strip())
                if m:
                    mac, nm = m.group(1), m.group(2).strip()
                    if not nm or nm.replace("-", ":") == mac.upper():
                        v, _ = lookup_oui(mac)
                        nm = v if v != "Unknown" else "<unnamed>"
                    devs.append({"mac": mac, "name": nm})
            return self._send(200, {"devices": devs})
        if u.path == "/api/nmap/start":
            tgt = str(body.get("target", "")).strip() or _default_subnet()
            mode = str(body.get("mode", "quick"))
            if tgt.startswith("-") or not re.match(r"^[0-9A-Za-z._:/-]+$", tgt):
                return self._send(200, {"error": "Invalid target"})
            with _WEB_NMAP["lock"]:
                if _WEB_NMAP["proc"]:
                    try:
                        os.killpg(os.getpgid(_WEB_NMAP["proc"].pid), signal.SIGTERM)
                    except Exception:
                        pass
                _WEB_NMAP["running"] = True
            out_dir = os.path.join(profile_dir(st["profile"]), "loot", "nmap")
            threading.Thread(target=_nmap_worker, args=(tgt, mode, out_dir), daemon=True).start()
            return self._send(200, {"ok": True})
        if u.path == "/api/nmap/stop":
            with _WEB_NMAP["lock"]:
                _WEB_NMAP["running"] = False
                _WEB_NMAP["status"] = "Stopped"
                if _WEB_NMAP["proc"]:
                    try:
                        os.killpg(os.getpgid(_WEB_NMAP["proc"].pid), signal.SIGTERM)
                    except Exception:
                        pass
                    _WEB_NMAP["proc"] = None
            return self._send(200, {"ok": True})
        if u.path == "/api/nmap":
            tgt = str(body.get("target", "")).strip()
            flg = shlex.split(str(body.get("flags", "-sn")))
            if not tgt or tgt.startswith("-"):
                return self._send(200, {"error": "Invalid target"})
            out_f = os.path.join(profile_dir(st["profile"]), "loot", "nmap", "%s-web.txt" % time.strftime("%Y%m%d-%H%M%S"))
            r = subprocess.run(sudo_prefix() + ["nmap"] + flg + ["-oN", out_f, tgt], capture_output=True, text=True, timeout=120)
            return self._send(200, {"output": r.stdout + r.stderr, "saved": out_f})
        if u.path == "/api/tor_toggle":
            if _tornet_running():
                stop_tornet_bg()
            else:
                start_tornet_bg(st)
                time.sleep(1)
            return self._send(200, {"running": _tornet_running()})
        if u.path == "/api/ir/export":
            sigs = list_signals(st, "ir")
            if not sigs:
                return self._send(200, {"ok": False, "error": "No saved IR signals to export"})
            p = export_flipper_ir(st["profile"] + "_saved", sigs)
            return self._send(200, {"ok": True, "path": p})
        if u.path == "/api/ir/sweep_start":
            _IR_QE["running"] = False
            time.sleep(0.15)
            mode = str(body.get("mode", "tv"))
            proto = str(body.get("proto", "NEC"))
            raw_a = str(body.get("addr", "0x04")).strip()
            try:
                ca = int(raw_a, 16) if raw_a.lower().startswith("0x") else int(raw_a)
            except ValueError:
                ca = 0
            threading.Thread(target=_ir_qe_worker, args=(st, cfg, mode, proto, ca, int(body.get("delay", 300) or 300)), daemon=True).start()
            return self._send(200, {"ok": True})
        if u.path == "/api/ir/sweep_stop":
            _IR_QE["running"] = False
            return self._send(200, {"ok": True})
        if u.path == "/api/ir/sweep_hit":
            with _IR_QE["lock"]:
                pr, ad, cm = _IR_QE["proto"], _IR_QE["addr"], _IR_QE["cmd"]
            p = _ir_qe_save_hit(st, pr, ad, cm)
            return self._send(200, {"ok": True, "saved": "%s 0x%02X:0x%02X" % (pr, ad, cm), "path": p})
        if u.path == "/api/ir/qe_rename":
            cid, nm = str(body.get("id", "")).strip(), str(body.get("name", "")).strip()
            if cid and nm:
                qcfg = _load_ir_qe_cfg()
                qcfg["names"][cid] = nm
                _save_ir_qe_cfg(qcfg)
            return self._send(200, {"ok": True})
        if u.path == "/api/ir/qe_add":
            nm = str(body.get("name", "")).strip()
            raw_p = str(body.get("pairs", ""))
            pairs = []
            for tok in raw_p.replace(";", ",").split(","):
                if ":" in tok:
                    try:
                        a, c = tok.strip().split(":", 1)
                        pairs.append([int(a, 16) & 0xFF, int(c, 16) & 0xFF])
                    except ValueError:
                        pass
            if not nm or not pairs:
                return self._send(200, {"ok": False, "error": "Need name and hex addr:cmd pairs"})
            cid = "c_" + re.sub(r"[^a-z0-9_]+", "_", nm.lower()).strip("_")
            qcfg = _load_ir_qe_cfg()
            qcfg["custom"][cid] = {"name": nm, "pairs": pairs}
            _save_ir_qe_cfg(qcfg)
            return self._send(200, {"ok": True, "id": cid})
        if u.path == "/api/ir/qe_reset":
            qcfg = _load_ir_qe_cfg()
            qcfg["names"] = {}
            _save_ir_qe_cfg(qcfg)
            return self._send(200, {"ok": True})
        if u.path == "/api/irdb/files":
            return self._send(200, {"files": _irdb_files(body.get("cat", ""), body.get("q", ""), limit=250)})
        if u.path == "/api/irdb/load":
            fp = _irdb_safe_path(body.get("rel", ""))
            if not fp:
                return self._send(200, {"buttons": []})
            c = parse_flipper_ir_file(fp)
            return self._send(200, {"name": c["name"], "buttons": [{"name": b["name"]} for b in c["buttons"]]})
        if u.path == "/api/irdb/send_btn":
            fp = _irdb_safe_path(body.get("rel", ""))
            bi = int(body.get("bi", 0))
            if not fp:
                return self._send(200, {"ok": False, "error": "Not found"})
            c = parse_flipper_ir_file(fp)
            b = c["buttons"][bi]
            if b.get("type") == "raw":
                p, f = b["data"], b.get("carrier", 38000)
            else:
                p, f = encode_ir_protocol(b["protocol"], b["address"], b["command"])
            ok, err, _ = ir_send(p, cfg, carrier=f)
            return self._send(200, {"ok": ok, "error": err})
        if u.path == "/api/irdb/power_list":
            items = []
            for f in _irdb_files(body.get("cat", ""), body.get("q", ""), limit=120):
                fp = _irdb_safe_path(f["rel"])
                if not fp:
                    continue
                try:
                    c = parse_flipper_ir_file(fp)
                    for bi, b in enumerate(c["buttons"]):
                        if re.search(r"\b(power|pwr|on|off|standby|cool|heat|stop)\b", b["name"], re.IGNORECASE):
                            items.append({"rel": f["rel"], "label": f["label"], "bi": bi, "btn_name": b["name"]})
                            if len(items) >= 200:
                                return self._send(200, {"items": items})
                except Exception:
                    continue
            return self._send(200, {"items": items})
        if u.path == "/api/panic":
            panic_wipe(st, halt=bool(body.get("halt")))
            return self._send(200, {"ok": True})
        if u.path == "/api/vanish/doctor":
            return self._send(200, {"lines": vanish_doctor()})
        if u.path == "/api/vanish/set":
            ok, msg = vanish_start(body.get("target", ""), ios17=bool(body.get("ios17")))
            return self._send(200, {"ok": ok, "msg": msg})
        if u.path == "/api/vanish/clear":
            ok, msg = vanish_stop(ios17=bool(body.get("ios17")))
            return self._send(200, {"ok": ok, "msg": msg})
        if u.path == "/api/vanish/tunnel":
            on, msg = vanish_tunnel_toggle()
            return self._send(200, {"on": on, "msg": msg})
        if u.path == "/api/cmd/run":
            cmd = str(body.get("cmd", "")).strip()
            if not cmd:
                return self._send(200, {"ok": False, "error": "Empty command"})
            if body.get("tmux"):
                ok, msg = send_to_second_term(cmd)
                return self._send(200, {"ok": ok, "msg": msg})
            try:
                r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=45, cwd=UPLOADS_DIR if os.path.isdir(UPLOADS_DIR) else None)
                return self._send(200, {"ok": r.returncode == 0, "output": (r.stdout + r.stderr).strip() or "(exit %d)" % r.returncode})
            except subprocess.TimeoutExpired:
                return self._send(200, {"ok": False, "error": "Timed out (45s) - use 'Send to 2nd Term' for long scripts"})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)})
        if u.path == "/api/files/upload":
            import base64
            fn = os.path.basename(str(body.get("name", "")).strip())
            if not fn or fn in (".", ".."):
                return self._send(200, {"ok": False, "error": "Invalid filename"})
            os.makedirs(UPLOADS_DIR, exist_ok=True)
            fp = os.path.join(UPLOADS_DIR, fn)
            try:
                raw_b = base64.b64decode(str(body.get("data", "")))
                with open(fp, "wb") as f:
                    f.write(raw_b)
                if fn.endswith((".py", ".sh")):
                    os.chmod(fp, 0o755)
                return self._send(200, {"ok": True, "path": fp, "size": len(raw_b)})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)})
        if u.path == "/api/files/delete":
            fn = os.path.basename(str(body.get("name", "")).strip())
            fp = os.path.join(UPLOADS_DIR, fn)
            if fn and os.path.isfile(fp):
                os.remove(fp)
            return self._send(200, {"ok": True})
        if u.path == "/api/power":
            act = body.get("action")
            if act in ("reboot", "poweroff"):
                threading.Timer(0.8, lambda: subprocess.call(sudo_prefix() + [act])).start()
                return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})

def _ensure_web_cert():
    os.makedirs(HOME, exist_ok=True)
    cert = os.path.join(HOME, "web_cert.pem")
    key = os.path.join(HOME, "web_key.pem")
    if os.path.isfile(cert) and os.path.isfile(key):
        return cert, key
    if shutil.which("openssl"):
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", key, "-out", cert, "-days", "3650",
            "-subj", "/CN=ikaros.local",
            "-addext", "subjectAltName=" + ",".join(["IP:127.0.0.1"] + ["IP:%s" % ip for ip, _ in _local_ips()] + ["DNS:ikaros.local"]),
        ], capture_output=True, timeout=15)
        try:
            os.chmod(key, 0o600)
        except OSError:
            pass
    return (cert, key) if (os.path.isfile(cert) and os.path.isfile(key)) else (None, None)

def serve_ui(host="0.0.0.0", port=8080, use_tls=True):
    import ssl
    st = load_state()
    ensure_profile(st["profile"])
    if st.get("auto_tornet", True):
        threading.Thread(target=start_tornet_bg, args=(st,), daemon=True).start()
    srv = http.server.ThreadingHTTPServer((host, port), WebHandler)
    srv.st = st
    srv.tls = False
    if use_tls:
        cert, key = _ensure_web_cert()
        if cert and key:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=cert, keyfile=key)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            srv.tls = True
    scheme = "https" if srv.tls else "http"
    print("IKAROS ONE Web Console (Login Protected) on %s://%s:%d/" % (scheme, host, port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    if "--ethsniff" in sys.argv:
        idx = sys.argv.index("--ethsniff")
        mode = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "live"
        ifn = sys.argv[idx + 2] if len(sys.argv) > idx + 2 else "eth0"
        bpf = sys.argv[sys.argv.index("--filter") + 1] if "--filter" in sys.argv else None
        ethsniff_cli(mode, ifn, bpf=bpf)
        sys.exit(0)
    if "--panic-wipe" in sys.argv:
        st = load_state()
        panic_wipe(st, halt="--halt" in sys.argv)
        sys.exit(0)
    if "--ui" in sys.argv:
        serve_ui(port=int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8080,
                 use_tls="--http" not in sys.argv)
        sys.exit(0)
    if curses is None:
        sys.exit("IKAROS requires 'curses' (Linux / Raspberry Pi terminal).")
    if getattr(os, "geteuid", lambda: 0)() != 0 and shutil.which("sudo") and sys.stdin.isatty():
        os.execvp("sudo", ["sudo", sys.executable, os.path.abspath(__file__)] + sys.argv[1:])
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
