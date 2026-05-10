#!/usr/bin/env python3
"""
ITL Talos HardenedOS — Onboarder Node Wizard
Runs on Alpine Linux live USB. Handles ZTP and offline provisioning.

Kernel args consumed:
  itl.role=<controlplane|worker-infra|worker-app>
  itl.mode=<ztp|offline|shell>
  itl.reg_url=<URL>
  itl.target_disk=<device>
  itl.auto_confirm=yes
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

# ── ANSI helpers ──────────────────────────────────────────────────────────────
_TTY = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def cyan(t):    return _c("1;36", t)
def green(t):   return _c("1;32", t)
def yellow(t):  return _c("1;33", t)
def red(t):     return _c("1;31", t)
def bold(t):    return _c("1", t)


def log(msg: str):
    ts = time.strftime("%H:%M:%S")
    print(f"  [{ts}] {msg}", flush=True)


def warn(msg: str):
    print(f"  {yellow('[!]')} {msg}", flush=True)


def die(msg: str):
    print(f"\n  {red('[FATAL]')} {msg}\n", flush=True)
    print("  Press Enter to open a debug shell...", end="", flush=True)
    try:
        input()
    except Exception:
        pass
    os.execlp("/bin/sh", "/bin/sh")


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


def run_ok(cmd: list[str]) -> bool:
    return run(cmd).returncode == 0


# ── Kernel cmdline ────────────────────────────────────────────────────────────
def _cmdline() -> dict[str, str]:
    try:
        parts = Path("/proc/cmdline").read_text().split()
    except OSError:
        return {}
    out: dict[str, str] = {}
    for p in parts:
        if "=" in p:
            k, _, v = p.partition("=")
            out[k] = v
        else:
            out[p] = "1"
    return out


_KARGS = _cmdline()


def karg(key: str, default: str = "") -> str:
    return _KARGS.get(key, default)


# ── Config from /etc/itl/reg.conf ────────────────────────────────────────────
def _load_conf() -> dict[str, str]:
    conf: dict[str, str] = {}
    try:
        for line in Path("/etc/itl/reg.conf").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                conf[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return conf


_CONF = _load_conf()


def cfg(key: str, default: str = "") -> str:
    return os.environ.get(key) or _CONF.get(key) or default


# ── Runtime config ────────────────────────────────────────────────────────────
REG_URL = cfg("ITL_REG_URL") or karg("itl.reg_url") or "https://reg.itlusions.com"
ROLE = cfg("ITL_ROLE") or karg("itl.role", "")
MODE = cfg("ITL_MODE") or karg("itl.mode", "")
AUTO = cfg("ITL_AUTO_CONFIRM") or karg("itl.auto_confirm", "")
TARGET = cfg("ITL_TARGET_DISK") or karg("itl.target_disk", "")
STATE = Path("/tmp/itl")
STATE.mkdir(parents=True, exist_ok=True)


# ── Banner ────────────────────────────────────────────────────────────────────
def banner(subtitle: str = ""):
    os.system("clear 2>/dev/null || true")
    print(cyan("  ╔══════════════════════════════════════════════════════╗"))
    print(cyan("  ║") + bold("   ITlusions — Talos HardenedOS Onboarder v1.0      ") + cyan("║"))
    if subtitle:
        label = f"  {subtitle:<50}"
        print(cyan("  ║") + label + cyan("║"))
    print(cyan("  ╚══════════════════════════════════════════════════════╝"))
    _ip = _get_ip()
    print(f"\n  Kernel  : {bold(os.uname().release)}")
    print(f"  IP      : {bold(_ip or 'not configured')}")
    print(f"  Reg URL : {bold(REG_URL)}")
    print()


def _get_ip() -> str:
    r = run(["ip", "-4", "addr", "show", "scope", "global"])
    m = re.search(r"inet (\S+)/", r.stdout)
    return m.group(1) if m else ""


# ── Network ───────────────────────────────────────────────────────────────────
def setup_network() -> bool:
    if _get_ip():
        return True
    log("Requesting DHCP lease...")
    ifaces = [
        p.name for p in Path("/sys/class/net").iterdir()
        if p.name != "lo"
    ]
    for iface in ifaces[:4]:
        run(["ip", "link", "set", iface, "up"])
        r = run(["udhcpc", "-i", iface, "-t", "15", "-n", "-q"])
        if r.returncode == 0:
            log(f"DHCP OK on {iface}  ({_get_ip()})")
            return True
    warn("No DHCP lease obtained — network may be unavailable")
    return False


# ── Hardware identity ─────────────────────────────────────────────────────────
def hw_identity() -> dict[str, str]:
    def dmi(name: str) -> str:
        try:
            return Path(f"/sys/class/dmi/id/{name}").read_text().strip()
        except OSError:
            return "n/a"

    def mac() -> str:
        r = run(["ip", "link", "show"])
        m = re.search(r"link/ether ([0-9a-f:]{17})", r.stdout)
        return m.group(1) if m else "n/a"

    return {
        "uuid":    dmi("product_uuid").lower(),
        "serial":  dmi("chassis_serial"),
        "product": dmi("product_name"),
        "mac":     mac(),
    }


# ── TPM EK ────────────────────────────────────────────────────────────────────
def read_tpm_ek() -> tuple[str, str]:
    """Return (fingerprint, cert_pem_b64) from the TPM EK.

    fingerprint   — SHA-256 hex (64 chars) of the raw EK material bytes
    cert_pem_b64  — base64-encoded raw bytes of EK cert/pubkey (for service verification)

    Falls back to a UUID-derived fingerprint (still 64-char hex) if no TPM is found.
    """
    ek_pem = STATE / "ek.pem"
    if not shutil.which("tpm2_flushcontext"):
        warn("tpm2-tools not found — skipping TPM EK read")
        return _uuid_fallback_fp(), ""

    run(["tpm2_flushcontext", "--transient-object"])

    for nv in ["0x01c00002", "0x01c0000a"]:
        r = run(["tpm2_getekcertificate", "--ek-certificate", str(ek_pem), "--nv-index", nv])
        if r.returncode == 0:
            log(f"EK cert read from NV {nv}")
            data = ek_pem.read_bytes()
            fp = hashlib.sha256(data).hexdigest()
            cert_b64 = base64.b64encode(data).decode()
            log(f"EK fingerprint: {fp}")
            return fp, cert_b64

    # Fallback: transient EK public key
    ctx = STATE / "ek.ctx"
    pub = STATE / "ek.pub"
    r1 = run(["tpm2_createek", "--ek-context", str(ctx), "--key-algorithm", "rsa", "--public", str(pub)])
    if r1.returncode != 0:
        warn("No TPM available — will use UUID fingerprint")
        return _uuid_fallback_fp(), ""
    data = pub.read_bytes()
    fp = hashlib.sha256(data).hexdigest()
    pub_b64 = base64.b64encode(data).decode()
    log(f"EK public key fingerprint: {fp}")
    return fp, pub_b64


def _uuid_fallback_fp() -> str:
    """Return a stable 64-char hex fingerprint derived from the system UUID.

    This satisfies the service's ek_fingerprint validator when no TPM is present.
    """
    hw = hw_identity()
    fp = hashlib.sha256(hw["uuid"].encode()).hexdigest()
    warn(f"No-TPM fingerprint (UUID-derived): {fp}")
    return fp


# ── Disk detection ────────────────────────────────────────────────────────────
def detect_disk() -> str:
    if TARGET:
        return TARGET
    candidates = ["/dev/nvme0n1", "/dev/sda", "/dev/vda", "/dev/sdb"]
    for dev in candidates:
        if Path(dev).is_block_device():
            return dev
    # Interactive fallback — list from /sys/block (no lsblk needed)
    print()
    sys_block = Path("/sys/block")
    if sys_block.exists():
        print("  Available block devices:")
        for entry in sorted(sys_block.iterdir()):
            size_file = entry / "size"
            try:
                sectors = int(size_file.read_text().strip())
                size_gb = round(sectors * 512 / 1024**3, 1)
                print(f"    /dev/{entry.name}  {size_gb} GB")
            except Exception:
                print(f"    /dev/{entry.name}")
    return input("\n  Enter target disk device (e.g. /dev/sda): ").strip()


def disk_size(dev: str) -> str:
    # Read from /sys/block/<name>/size (512-byte sectors) — no lsblk needed
    try:
        name = Path(dev).name
        sectors = int(Path(f"/sys/block/{name}/size").read_text().strip())
        gb = round(sectors * 512 / 1024**3, 1)
        return f"{gb} GB"
    except Exception:
        return "?"


# ── Role selection menu ───────────────────────────────────────────────────────
ROLES = {
    "1": ("controlplane", "ztp",     "Control Plane",            "[ZTP — network required]"),
    "2": ("worker-infra", "ztp",     "Worker — Infrastructure",  "[ZTP — network required]"),
    "3": ("worker-app",   "ztp",     "Worker — Application",     "[ZTP — network required]"),
    "4": ("worker-app",   "offline", "Offline Install",          "[USB bundle, no network]"),
    "5": ("",             "shell",   "Drop to shell",            ""),
}


def select_role() -> tuple[str, str]:
    while True:
        banner("Select node role")
        print(bold("  Node role:") + "\n")
        for key, (_, _, label, note) in ROLES.items():
            print(f"   {bold(key)})  {label:<32}  {yellow(note) if note else ''}")
        print()
        try:
            choice = input("  Choice [1-5, default 3, auto in 60s]: ").strip() or "3"
        except EOFError:
            choice = "3"

        if choice not in ROLES:
            warn(f"Invalid choice '{choice}'")
            time.sleep(1)
            continue

        role, mode, label, _ = ROLES[choice]
        if mode == "shell":
            log("Opening shell. Run python3 /etc/itl/wizard.py to restart.")
            os.execlp("/bin/sh", "/bin/sh")

        log(f"Selected: {label}  ({mode})")
        return role, mode


# ── Confirmation screen ───────────────────────────────────────────────────────
def confirm(role: str, mode: str, target: str, hw: dict[str, str]):
    banner("Provisioning Summary")
    size = disk_size(target) if Path(target).is_block_device() else "?"
    rows = [
        ("Role",        role),
        ("Mode",        mode),
        ("Target disk", f"{target}  ({size})"),
        ("Product",     hw["product"][:38]),
        ("UUID",        hw["uuid"][:38]),
        ("MAC",         hw["mac"]),
        ("Reg URL",     REG_URL[:38]),
    ]
    width = 52
    print("  ┌" + "─" * width + "┐")
    for label, value in rows:
        line = f"  {label:<14}: {value}"
        print(f"  │ {line:<{width-2}} │")
    print("  ├" + "─" * width + "┤")
    print("  │ " + red(f"{'ALL DATA ON TARGET DISK WILL BE ERASED':<{width-2}}") + " │")
    print("  └" + "─" * width + "┘\n")

    if not Path(target).is_block_device():
        die(f"Device {target!r} is not a block device.")

    if AUTO == "yes":
        log("Auto-confirmed (itl.auto_confirm=yes)")
        return

    answer = input("  Type 'yes' to provision, anything else to abort: ").strip()
    if answer != "yes":
        log("Aborted by operator.")
        os.execlp("/bin/sh", "/bin/sh")


# ── Package install ───────────────────────────────────────────────────────────
_PKG_DIRS = ["/media/cdrom/packages", "/media/sr0/packages",
             "/media/dvd/packages", "/media/usbdisk/packages"]

def _offline_pkg_dir() -> str | None:
    for d in _PKG_DIRS:
        if list(Path(d).glob("*.apk")) if Path(d).is_dir() else []:
            return d
    return None


def install_packages(*packages: str):
    # Packages are pre-baked into the squashfs by mkimage — nothing to install.
    # Verify they are present; fall back to offline bundle or network only if missing.
    missing = [p for p in packages if not _pkg_installed(p)]
    if not missing:
        return
    log(f"Installing missing packages: {' '.join(missing)}")
    pkg_dir = _offline_pkg_dir()
    if pkg_dir:
        apks = list(Path(pkg_dir).glob("*.apk"))
        r = run(["apk", "add", "--allow-untrusted", "--force-non-repository",
                 *[str(a) for a in apks]], capture_output=False)
    else:
        r = run(["apk", "add", "--no-cache", *missing], capture_output=False)
    if r.returncode != 0:
        die(f"apk install failed for: {' '.join(missing)}")


def _pkg_installed(pkg: str) -> bool:
    return run(["apk", "info", "-e", pkg]).returncode == 0


# ── HTTP helpers ──────────────────────────────────────────────────────────────
def http_get(url: str, timeout: int = 15) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    except urllib.error.URLError as e:
        die(f"HTTP GET {url} failed: {e}")


def http_post_json(url: str, payload: dict, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data,
                                  headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        die(f"HTTP POST {url} returned {e.code}: {body}")
    except urllib.error.URLError as e:
        die(f"HTTP POST {url} failed: {e}")


def download_file(url: str, dest: Path):
    """Download with a progress bar."""
    log(f"Downloading: {url}")

    def _reporthook(count, block_size, total_size):
        if total_size <= 0:
            return
        pct = min(100, int(count * block_size * 100 / total_size))
        done = pct // 2
        bar = "█" * done + "░" * (50 - done)
        mb_done = count * block_size / 1_048_576
        mb_total = total_size / 1_048_576
        print(f"\r  [{bar}] {pct:3d}%  {mb_done:.1f}/{mb_total:.1f} MB", end="", flush=True)

    try:
        urllib.request.urlretrieve(url, dest, reporthook=_reporthook)
    except urllib.error.URLError as e:
        die(f"Download failed: {e}")
    print()
    log(f"Saved: {dest}  ({dest.stat().st_size / 1_048_576:.1f} MB)")


# ── Registration Service ──────────────────────────────────────────────────────
def ztp_register(hw: dict, ek_fp: str, ek_cert_pem: str, role: str) -> dict:
    healthz = f"{REG_URL}/healthz"
    log(f"Checking Registration Service: {healthz}")
    try:
        http_get(healthz, timeout=8)
    except SystemExit:
        die(f"Cannot reach {healthz}\n  Check network or choose Offline Install.")

    log(f"Registering machine (role: {role}) ...")
    # Determine EK source: cert if we have a full cert PEM, pub if we have a raw pubkey,
    # none if no TPM available at all.
    ek_source = "cert" if ek_cert_pem else "none"
    payload = {
        "ek_fingerprint": ek_fp,
        "ek_cert_pem":    ek_cert_pem,
        "ek_source":      ek_source,
        "hw_uuid":        hw["uuid"],
        "hw_mac":         hw["mac"],
        "hw_serial":      hw["serial"],
        "hw_product":     hw["product"],
        "desired_role":   role,
    }
    response = http_post_json(f"{REG_URL}/api/v1/register", payload)
    log(f"Assigned role : {response.get('role', '?')}")
    log(f"Machine ID    : {response.get('machine_id', '?')}")
    log(f"Config URL    : {response.get('config_url', '?')}")
    return response


# ── Offline bundle ────────────────────────────────────────────────────────────
def find_offline_iso() -> Path:
    log("Offline mode: scanning USB partitions for /itl/talos.iso ...")
    for dev in sorted(Path("/dev").glob("sd?[0-9]")) + sorted(Path("/dev").glob("mmcblk?p?")):
        if not dev.is_block_device():
            continue
        mnt = Path(f"/mnt/usb-{dev.name}")
        mnt.mkdir(parents=True, exist_ok=True)
        r = run(["mount", str(dev), str(mnt)])
        if r.returncode != 0:
            continue
        iso = mnt / "itl" / "talos.iso"
        if iso.exists():
            log(f"Found offline ISO: {iso}  ({iso.stat().st_size / 1_048_576:.1f} MB)")
            return iso
        run(["umount", str(mnt)])
    die("No offline ISO found on any USB partition at /itl/talos.iso")


# ── Talos ISO config injection ────────────────────────────────────────────────
def inject_talos_config_url(iso_path: Path, config_url: str) -> Path:
    """Patch the downloaded Talos ISO to include talos.config=<config_url> in GRUB.

    Talos reads `talos.config=<url>` from the kernel cmdline at first boot and
    fetches its MachineConfig from that URL. Without this, Talos enters
    maintenance mode and waits for talosctl.

    Returns the path to the patched ISO (replaces in-place, returns same path).
    """
    if not shutil.which("xorriso"):
        warn("xorriso not found — skipping config URL injection. Talos will boot in maintenance mode.")
        return iso_path

    log(f"Injecting talos.config URL into ISO GRUB menu ...")

    # Extract the stock grub.cfg from the ISO
    orig_cfg = STATE / "grub-orig.cfg"
    r = run(["xorriso", "-osirrox", "on", "-indev", str(iso_path),
             "-extract", "/boot/grub/grub.cfg", str(orig_cfg)])
    if r.returncode != 0 or not orig_cfg.exists():
        warn("Could not extract grub.cfg from Talos ISO — skipping config injection")
        return iso_path

    orig = orig_cfg.read_text()

    # Append talos.config= to every linux kernel line that doesn't already have it
    patched_lines = []
    for line in orig.splitlines():
        stripped = line.rstrip()
        if re.match(r'\s*(linux|linuxefi)\s+/', stripped) and "talos.config=" not in stripped:
            stripped = f"{stripped} talos.config={config_url}"
        patched_lines.append(stripped)
    patched = "\n".join(patched_lines) + "\n"

    new_cfg = STATE / "grub-patched.cfg"
    new_cfg.write_text(patched)

    # Replace grub.cfg in the ISO
    patched_iso = iso_path.with_suffix(".patched.iso")
    r2 = run(["xorriso",
              "-indev",  str(iso_path),
              "-outdev", str(patched_iso),
              "-boot_image", "any", "replay",
              "-map", str(new_cfg), "/boot/grub/grub.cfg",
              "-commit"])
    if r2.returncode != 0:
        warn(f"xorriso patching failed (rc={r2.returncode}) — using unpatched ISO")
        return iso_path

    iso_path.unlink()
    patched_iso.rename(iso_path)
    log("Config URL injected into Talos ISO GRUB.")
    return iso_path



def write_iso(iso: Path, target: str):
    log(f"Unmounting {target} partitions...")
    for part in sorted(Path("/dev").glob(Path(target).name + "*")):
        run(["umount", str(part)])

    log(f"Writing {iso.name} ({iso.stat().st_size / 1_048_576:.1f} MB) → {target}")
    proc = subprocess.Popen(
        ["dd", f"if={iso}", f"of={target}", "bs=4M", "conv=fsync"],
        stderr=subprocess.PIPE, text=True
    )

    # Forward dd's progress output (dd writes to stderr)
    if proc.stderr:
        for line in proc.stderr:
            print(f"  {line.rstrip()}", flush=True)
    proc.wait()
    if proc.returncode != 0:
        die(f"dd exited with code {proc.returncode}")

    run(["sync"])
    log("Write complete.")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    global ROLE, MODE

    # Shell mode — drop immediately
    if MODE == "shell":
        log("Shell mode (itl.mode=shell). Run 'python3 /etc/itl/wizard.py' to restart.")
        return

    setup_network()

    # Role selection
    if ROLE:
        banner(f"Role: {ROLE}  |  Mode: {MODE or 'ztp'}")
        log(f"Role pre-selected via kernel arg: {ROLE}")
        if not MODE:
            MODE = "ztp"
    else:
        ROLE, MODE = select_role()

    # Hardware
    hw = hw_identity()

    # Target disk
    target = detect_disk()
    if not target:
        die("No target disk found. Set kernel arg: itl.target_disk=/dev/sdX")

    # Confirm
    confirm(ROLE, MODE, target, hw)

    # Install runtime deps
    install_packages("curl", "jq", "openssl", "tpm2-tools")

    # Get ISO
    if MODE == "offline":
        iso_path = find_offline_iso()
    else:
        # ZTP
        ek_fp, ek_cert_pem = read_tpm_ek()
        response = ztp_register(hw, ek_fp, ek_cert_pem, ROLE)
        iso_url = response.get("iso_url")
        if not iso_url:
            die(f"Registration response missing iso_url.\nFull response: {response}")
        iso_path = STATE / "talos.iso"
        download_file(iso_url, iso_path)
        # Patch talos.config= into the ISO so Talos auto-fetches its MachineConfig
        config_url = response.get("config_url", "")
        if config_url:
            inject_talos_config_url(iso_path, config_url)
        else:
            warn("No config_url in registration response — Talos will boot in maintenance mode")

    # Write
    write_iso(iso_path, target)

    # Done
    print()
    print(green("  ╔══════════════════════════════════════════════════════╗"))
    print(green("  ║          Provisioning complete!                      ║"))
    print(green("  ╚══════════════════════════════════════════════════════╝"))
    print()
    print("  Remove the USB drive.")
    print(f"  The node will reboot into Talos and fetch config from:")
    print(f"    {bold(REG_URL)}")
    print()
    for i in range(10, 0, -1):
        print(f"\r  Rebooting in {i}s... (Ctrl-C to cancel)  ", end="", flush=True)
        time.sleep(1)
    print()
    run(["reboot"])


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n  Interrupted. Opening shell.")
        os.execlp("/bin/sh", "/bin/sh")
