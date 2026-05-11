"""Hardware detection: identity, GPUs, disks, TPM EK."""
from __future__ import annotations

import base64
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

from .tui import log, warn


# ── Subprocess helper ──────────────────────────────────────────────────────────
def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


# ── System identity ───────────────────────────────────────────────────────────
def hw_identity() -> dict[str, str]:
    """Return {uuid, serial, product, mac} from DMI and network interfaces."""
    def dmi(name: str) -> str:
        try:
            return Path(f"/sys/class/dmi/id/{name}").read_text().strip()
        except OSError:
            return "n/a"

    def mac() -> str:
        r = _run(["ip", "link", "show"])
        m = re.search(r"link/ether ([0-9a-f:]{17})", r.stdout)
        return m.group(1) if m else "n/a"

    return {
        "uuid":    dmi("product_uuid").lower(),
        "serial":  dmi("chassis_serial"),
        "product": dmi("product_name"),
        "mac":     mac(),
    }


# ── GPU detection ─────────────────────────────────────────────────────────────
_GPU_CLASSES = {"0x0300", "0x0302", "0x0380"}   # VGA, 3D controller, Display
_GPU_VENDORS = {
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x8086": "Intel",
}


def detect_gpus() -> list[dict]:
    """Scan /sys/bus/pci/devices for display/compute controllers.

    Returns list of dicts: {vendor, vendor_id, device_id, class_id, name}.
    No external binaries required.
    """
    gpus: list[dict] = []
    pci_root = Path("/sys/bus/pci/devices")
    if not pci_root.exists():
        return gpus

    for dev in pci_root.iterdir():
        try:
            class_raw = (dev / "class").read_text().strip().lower()
            class_id  = hex(int(class_raw, 16) >> 8)
            if class_id not in _GPU_CLASSES:
                continue
            vendor_id   = (dev / "vendor").read_text().strip().lower()
            device_id   = (dev / "device").read_text().strip().lower()
            vendor_name = _GPU_VENDORS.get(vendor_id, "Unknown")
            gpus.append({
                "vendor":    vendor_name,
                "vendor_id": vendor_id,
                "device_id": device_id,
                "class_id":  class_id,
                "name":      f"{vendor_name} {device_id}",
            })
        except OSError:
            continue
    return gpus


# ── Disk detection ────────────────────────────────────────────────────────────
def detect_disks() -> list[dict]:
    """Return list of dicts: {dev, name, size_gb, model} from /sys/block."""
    disks: list[dict] = []
    sys_block = Path("/sys/block")
    if not sys_block.exists():
        return disks

    for entry in sorted(sys_block.iterdir()):
        name = entry.name
        # Skip loopback, ram, device-mapper, sr
        if name.startswith(("loop", "ram", "dm-", "sr")):
            continue
        try:
            sectors = int((entry / "size").read_text().strip())
            size_gb = round(sectors * 512 / 1024**3, 1)
        except Exception:
            size_gb = 0.0
        try:
            model = (entry / "device" / "model").read_text().strip()
        except OSError:
            model = ""
        disks.append({
            "dev":     f"/dev/{name}",
            "name":    name,
            "size_gb": size_gb,
            "model":   model,
        })
    return disks


def disk_size_str(dev: str) -> str:
    """Return human-readable size string for a block device."""
    try:
        name    = Path(dev).name
        sectors = int(Path(f"/sys/block/{name}/size").read_text().strip())
        gb      = round(sectors * 512 / 1024**3, 1)
        return f"{gb} GB"
    except Exception:
        return "?"


# ── TPM EK ────────────────────────────────────────────────────────────────────
def read_tpm_ek(state_dir: Path) -> tuple[str, str]:
    """Return (fingerprint: str, cert_pem_b64: str).

    Tries NV EK cert (0x01c00002, 0x01c0000a), then transient EK pubkey,
    then falls back to a UUID-derived fingerprint (no TPM).
    """
    if not shutil.which("tpm2_flushcontext"):
        warn("tpm2-tools not found — using UUID fingerprint")
        return _uuid_fallback(state_dir), ""

    _run(["tpm2_flushcontext", "--transient-object"])

    ek_pem = state_dir / "ek.pem"
    for nv in ("0x01c00002", "0x01c0000a"):
        r = _run(["tpm2_getekcertificate", "--ek-certificate", str(ek_pem), "--nv-index", nv])
        if r.returncode == 0:
            log(f"EK cert read from NV {nv}")
            data   = ek_pem.read_bytes()
            fp     = hashlib.sha256(data).hexdigest()
            cert64 = base64.b64encode(data).decode()
            log(f"EK fingerprint: {fp}")
            return fp, cert64

    # Transient EK public key fallback
    ctx = state_dir / "ek.ctx"
    pub = state_dir / "ek.pub"
    r1  = _run(["tpm2_createek", "--ek-context", str(ctx),
                "--key-algorithm", "rsa", "--public", str(pub)])
    if r1.returncode != 0:
        warn("No TPM available — using UUID fingerprint")
        return _uuid_fallback(state_dir), ""

    data   = pub.read_bytes()
    fp     = hashlib.sha256(data).hexdigest()
    pub64  = base64.b64encode(data).decode()
    log(f"EK public key fingerprint: {fp}")
    return fp, pub64


def _uuid_fallback(state_dir: Path) -> str:
    hw = hw_identity()
    fp = hashlib.sha256(hw["uuid"].encode()).hexdigest()
    warn(f"UUID-derived fingerprint: {fp}")
    return fp
