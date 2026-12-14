"""Discover the addresses an iPad can use to reach this Mac (LAN + Tailscale)."""
from __future__ import annotations

import ipaddress
import json
import re
import shutil
import subprocess
import time

TAILSCALE_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_cache: dict = {"t": 0.0, "v": None}


def _lan_ok(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and not (a.is_loopback or a.is_link_local or a.is_unspecified or a in _CGNAT)


def parse_ifconfig(text: str) -> list[str]:
    """IPv4s of non-utun interfaces from `ifconfig` output."""
    out, iface = [], ""
    for line in text.splitlines():
        m = re.match(r"^(\w+):", line)
        if m:
            iface = m.group(1)
        m = re.match(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", line)
        if m and not iface.startswith(("utun", "lo")) and _lan_ok(m.group(1)) and m.group(1) not in out:
            out.append(m.group(1))
    return out


def lan_ips() -> list[str]:
    try:
        r = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=3)
        return parse_ifconfig(r.stdout)
    except Exception:
        return []


def parse_tailscale(raw: str) -> list[dict]:
    try:
        me = json.loads(raw)["Self"]
    except Exception:
        return []
    out = []
    dns = str(me.get("DNSName") or "").rstrip(".")
    if dns:
        out.append({"kind": "tailscale-dns", "host": dns})
    for ip in me.get("TailscaleIPs") or []:
        try:
            if ipaddress.ip_address(ip).version == 4:
                out.append({"kind": "tailscale-ip", "host": ip})
                break
        except ValueError:
            continue
    return out


def tailscale_hosts() -> list[dict]:
    cands = [TAILSCALE_APP, shutil.which("tailscale")]
    for exe in (c for c in cands if c):
        try:
            r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=3)
        except Exception:
            continue
        if r.returncode == 0 and (got := parse_tailscale(r.stdout)):
            return got
    return []


def discover(use_cache: bool = True) -> list[dict]:
    now = time.monotonic()
    if use_cache and _cache["v"] is not None and now - _cache["t"] < 30:
        return list(_cache["v"])
    hosts = [{"kind": "lan", "host": ip} for ip in lan_ips()] + tailscale_hosts()
    _cache.update(t=now, v=hosts)
    return list(hosts)
