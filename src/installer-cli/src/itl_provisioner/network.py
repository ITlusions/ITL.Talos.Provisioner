"""Network setup: DHCP via udhcpc (BusyBox/Alpine) or dhcpcd."""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

from .tui import log, warn


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


def get_ip() -> str:
    r = _run(["ip", "-4", "addr", "show", "scope", "global"])
    m = re.search(r"inet (\S+)/", r.stdout)
    return m.group(1) if m else ""


def _wait_for_carrier(iface: str, timeout: int = 5) -> bool:
    """Wait until the interface has a carrier (link up). Returns True if carrier found."""
    carrier = Path(f"/sys/class/net/{iface}/carrier")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if carrier.read_text().strip() == "1":
                return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def _physical_ifaces() -> list[str]:
    """Return non-loopback, non-virtual interfaces that exist in /sys/class/net."""
    skip = {"lo", "sit0", "ip6tnl0", "tunl0"}
    net = Path("/sys/class/net")
    ifaces = [p.name for p in net.iterdir() if p.name not in skip]
    # prefer names that look like real NICs (eth*, en*, ens*, eno*)
    ifaces.sort(key=lambda n: (0 if re.match(r"^(eth|en)", n) else 1, n))
    return ifaces[:4]


def setup_network() -> bool:
    """Ensure a routable IP is configured. Returns True if successful."""
    if get_ip():
        return True
    log("Requesting DHCP lease...")

    dhcp_clients = []
    if shutil.which("udhcpc"):
        # -f foreground, -q quit after lease, -t tries, -T timeout per try
        dhcp_clients.append(["udhcpc", "-f", "-q", "-i", "{iface}", "-t", "10", "-T", "3"])
    if shutil.which("dhcpcd"):
        dhcp_clients.append(["dhcpcd", "--nobackground", "--timeout", "15", "{iface}"])
    if shutil.which("dhclient"):
        dhcp_clients.append(["dhclient", "-1", "-v", "{iface}"])

    if not dhcp_clients:
        warn("No DHCP client found (udhcpc/dhcpcd/dhclient)")
        return False

    for attempt in range(1, 4):  # up to 3 full rounds
        for iface in _physical_ifaces():
            _run(["ip", "link", "set", iface, "up"])
            has_carrier = _wait_for_carrier(iface, timeout=5)
            if not has_carrier:
                continue  # no cable/link on this iface
            for template in dhcp_clients:
                cmd = [part.replace("{iface}", iface) for part in template]
                r = _run(cmd)
                ip = get_ip()
                if r.returncode == 0 and ip:
                    log(f"DHCP OK on {iface}  ({ip})")
                    return True
        if get_ip():
            return True
        if attempt < 3:
            time.sleep(3)

    warn("No DHCP lease obtained — network may be unavailable")
    return False
