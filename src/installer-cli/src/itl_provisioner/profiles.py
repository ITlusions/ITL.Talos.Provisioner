"""OS profiles catalogue and recommendation logic."""
from __future__ import annotations

PROFILES: dict[str, dict] = {
    "itl-standard": {
        "id":          "itl-standard",
        "label":       "ITL Hardened Standard",
        "description": "Security-hardened Talos with LUKS2, TPM, and kernel hardening",
        "installer":   "ghcr.io/itlusions/itl-talos-hardened-os-installer:latest",
        "extensions":  [],
    },
    "itl-gpu": {
        "id":          "itl-gpu",
        "label":       "ITL Hardened — GPU / AI",
        "description": "Standard hardened image + NVIDIA container toolkit for GPU workloads",
        "installer":   "ghcr.io/itlusions/itl-talos-hardened-os-installer:latest",
        "extensions":  ["siderolabs/nvidia-container-toolkit"],
    },
    "itl-storage": {
        "id":          "itl-storage",
        "label":       "ITL Hardened — Storage Node",
        "description": "Optimised for Rook-Ceph, Longhorn, and high-throughput storage workloads",
        "installer":   "ghcr.io/itlusions/itl-talos-hardened-os-installer:latest",
        "extensions":  ["siderolabs/iscsi-tools", "siderolabs/util-linux-tools"],
    },
    "itl-proxmox": {
        "id":          "itl-proxmox",
        "label":       "ITL Hardened — Proxmox / KVM",
        "description": "Standard hardened image + QEMU guest agent for Proxmox/KVM hypervisors",
        "installer":   "ghcr.io/itlusions/itl-talos-hardened-os-installer:latest",
        "extensions":  ["siderolabs/qemu-guest-agent"],
    },
    "vanilla": {
        "id":          "vanilla",
        "label":       "Vanilla Talos",
        "description": "Upstream Talos Linux — no ITlusions branding or extensions",
        "installer":   "ghcr.io/siderolabs/installer:latest",
        "extensions":  [],
    },
}

ROLES: dict[str, tuple[str, str, str, str]] = {
    # key: (role_value, mode, label, note)
    "controlplane": ("controlplane", "ztp",     "Control Plane",           "[ZTP — network required]"),
    "worker-infra": ("worker-infra", "ztp",     "Worker — Infrastructure", "[ZTP — network required]"),
    "worker-app":   ("worker-app",   "ztp",     "Worker — Application",    "[ZTP — network required]"),
    "worker-gpu":   ("worker-gpu",   "ztp",     "Worker — GPU / AI",       "[ZTP — GPU workloads]"),
}


def recommend_role(gpus: list[dict]) -> tuple[str, str]:
    """Return (role_value, reason)."""
    import re
    from pathlib import Path

    discrete = [g for g in gpus if g["vendor_id"] in ("0x10de", "0x1002")]
    if discrete:
        return "worker-gpu", f"{discrete[0]['vendor']} GPU detected"

    try:
        meminfo = Path("/proc/meminfo").read_text()
        m = re.search(r"MemTotal:\s+(\d+) kB", meminfo)
        if m and int(m.group(1)) > 64 * 1024 * 1024:
            return "worker-infra", "High memory (>64 GB) — infrastructure role recommended"
    except OSError:
        pass

    return "worker-app", "Standard hardware — worker-app role recommended"


def recommend_profile(gpus: list[dict], role: str) -> tuple[str, str]:
    """Return (profile_id, reason)."""
    discrete = [g for g in gpus if g["vendor_id"] in ("0x10de", "0x1002")]
    if discrete:
        return "itl-gpu", f"{discrete[0]['vendor']} GPU detected — GPU profile recommended"
    if role == "worker-infra":
        return "itl-storage", "Infrastructure role — storage profile recommended"
    return "itl-standard", "Default hardened profile"
