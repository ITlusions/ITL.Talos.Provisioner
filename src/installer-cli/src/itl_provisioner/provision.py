"""ZTP provisioning: register, download ISO, write ISO, inject config."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from .tui import log, warn, die


# ── HTTP helpers ──────────────────────────────────────────────────────────────
def http_get(url: str, timeout: int = 15) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    except urllib.error.URLError as e:
        die(f"HTTP GET {url} failed: {e}")


def http_post_json(url: str, payload: dict, timeout: int = 30) -> dict:
    data = json.dumps(payload).encode()
    req  = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        die(f"HTTP POST {url} returned {e.code}: {body}")
    except urllib.error.URLError as e:
        die(f"HTTP POST {url} failed: {e}")


# ── Registration ──────────────────────────────────────────────────────────────
def register(
    reg_url:     str,
    hw:          dict,
    ek_fp:       str,
    ek_cert_pem: str,
    role:        str,
    gpus:        list[dict],
    profile:     dict,
) -> dict:
    """POST registration payload to {reg_url}/api/v1/register.

    Returns the response dict: {machine_id, iso_url, config_url, role, ...}
    """
    healthz = f"{reg_url}/healthz"
    log(f"Checking Registration Service: {healthz}")
    try:
        http_get(healthz, timeout=8)
    except SystemExit:
        die(f"Cannot reach {healthz}\n  Check network or use offline mode.")

    log(f"Registering machine (role: {role}, profile: {profile['id']}) ...")
    payload = {
        "ek_fingerprint": ek_fp,
        "ek_cert_pem":    ek_cert_pem,
        "ek_source":      "cert" if ek_cert_pem else "none",
        "hw_uuid":        hw["uuid"],
        "hw_mac":         hw["mac"],
        "hw_serial":      hw["serial"],
        "hw_product":     hw["product"],
        "desired_role":   role,
        "hw_gpus":        gpus,
        "hw_profile":     profile["id"],
        "profile_meta":   profile,
    }
    response = http_post_json(f"{reg_url}/api/v1/register", payload)
    log(f"Assigned role : {response.get('role', '?')}")
    log(f"Machine ID    : {response.get('machine_id', '?')}")
    log(f"Config URL    : {response.get('config_url', '?')}")
    return response


# ── ISO download ──────────────────────────────────────────────────────────────
def download_iso(url: str, dest: Path) -> None:
    """Stream ISO from URL to dest with a progress bar."""
    log(f"Downloading: {url}")

    def _progress(count: int, block_size: int, total_size: int) -> None:
        if total_size <= 0:
            return
        pct     = min(100, int(count * block_size * 100 / total_size))
        done    = pct // 2
        bar     = "\u2588" * done + "\u2591" * (50 - done)
        mb_done = count * block_size / 1_048_576
        mb_tot  = total_size / 1_048_576
        print(f"\r  [{bar}] {pct:3d}%  {mb_done:.1f}/{mb_tot:.1f} MB",
              end="", flush=True)

    try:
        urllib.request.urlretrieve(url, dest, reporthook=_progress)
    except urllib.error.URLError as e:
        die(f"Download failed: {e}")
    print()
    log(f"Saved: {dest}  ({dest.stat().st_size / 1_048_576:.1f} MB)")


# ── Offline ISO scan ──────────────────────────────────────────────────────────
def find_offline_iso() -> Path:
    """Scan USB partitions for /itl/talos.iso and return its path."""
    log("Offline mode: scanning USB partitions for /itl/talos.iso ...")
    import itertools
    devs = sorted(Path("/dev").glob("sd?[0-9]"))
    devs += sorted(Path("/dev").glob("mmcblk?p?"))
    for dev in devs:
        if not dev.is_block_device():
            continue
        mnt = Path(f"/mnt/usb-{dev.name}")
        mnt.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["mount", str(dev), str(mnt)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            continue
        iso = mnt / "itl" / "talos.iso"
        if iso.exists():
            log(f"Found offline ISO: {iso}  ({iso.stat().st_size / 1_048_576:.1f} MB)")
            return iso
        subprocess.run(["umount", str(mnt)], capture_output=True)
    die("No offline ISO found on any USB partition at /itl/talos.iso")


# ── GRUB config injection ─────────────────────────────────────────────────────
def inject_config_url(iso_path: Path, config_url: str, state_dir: Path) -> Path:
    """Patch talos.config=<url> into the ISO GRUB menu (in-place)."""
    if not shutil.which("xorriso"):
        warn("xorriso not found — skipping config URL injection")
        return iso_path

    log("Injecting talos.config URL into ISO GRUB menu ...")
    orig_cfg = state_dir / "grub-orig.cfg"
    r = subprocess.run(
        ["xorriso", "-osirrox", "on", "-indev", str(iso_path),
         "-extract", "/boot/grub/grub.cfg", str(orig_cfg)],
        capture_output=True, text=True,
    )
    if r.returncode != 0 or not orig_cfg.exists():
        warn("Could not extract grub.cfg — skipping config injection")
        return iso_path

    orig = orig_cfg.read_text()
    patched_lines = []
    for line in orig.splitlines():
        s = line.rstrip()
        if re.match(r"\s*(linux|linuxefi)\s+/", s) and "talos.config=" not in s:
            s = f"{s} talos.config={config_url}"
        patched_lines.append(s)
    new_cfg = state_dir / "grub-patched.cfg"
    new_cfg.write_text("\n".join(patched_lines) + "\n")

    patched_iso = iso_path.with_suffix(".patched.iso")
    r2 = subprocess.run(
        ["xorriso", "-indev", str(iso_path), "-outdev", str(patched_iso),
         "-boot_image", "any", "replay",
         "-map", str(new_cfg), "/boot/grub/grub.cfg", "-commit"],
        capture_output=True, text=True,
    )
    if r2.returncode != 0:
        warn(f"xorriso patching failed — using unpatched ISO")
        return iso_path

    iso_path.unlink()
    patched_iso.rename(iso_path)
    log("Config URL injected into Talos ISO GRUB.")
    return iso_path


# ── ISO write ─────────────────────────────────────────────────────────────────
def write_iso(iso: Path, target: str) -> None:
    """Write ISO to target block device using dd with 4 MB blocks."""
    log(f"Unmounting {target} partitions...")
    for part in sorted(Path("/dev").glob(Path(target).name + "*")):
        subprocess.run(["umount", str(part)], capture_output=True)

    size_mb = iso.stat().st_size / 1_048_576
    log(f"Writing {iso.name} ({size_mb:.1f} MB) \u2192 {target}")
    proc = subprocess.Popen(
        ["dd", f"if={iso}", f"of={target}", "bs=4M", "conv=fsync"],
        stderr=subprocess.PIPE, text=True,
    )
    if proc.stderr:
        for line in proc.stderr:
            print(f"  {line.rstrip()}", flush=True)
    proc.wait()
    if proc.returncode != 0:
        die(f"dd exited with code {proc.returncode}")
    subprocess.run(["sync"])
    log("Write complete.")
