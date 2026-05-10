"""
ITL Talos HardenedOS — Onboarder Node Wizard (FastAPI backend)

Runs inside the Debian live USB environment.
Frontend: Chromium kiosk → http://localhost:8080
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

log = logging.getLogger("itl.wizard")
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(message)s")

# ── Config ────────────────────────────────────────────────────────────────────
REG_URL = os.environ.get("ITL_REG_URL", "https://reg.itlusions.com")
STATE = Path("/tmp/itl")
STATE.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="ITL Talos Onboarder", version="2.0.0")

# ── SSE progress stream ───────────────────────────────────────────────────────
_progress_queue: asyncio.Queue[str] = asyncio.Queue()


def _emit(msg: str, level: str = "info"):
    """Push an event to the SSE queue (thread-safe via put_nowait)."""
    payload = json.dumps({"msg": msg, "level": level, "ts": time.strftime("%H:%M:%S")})
    _progress_queue.put_nowait(payload)
    log.info(msg)


# ── Hardware helpers (sync, run in executor) ──────────────────────────────────

def _dmi(name: str) -> str:
    try:
        return Path(f"/sys/class/dmi/id/{name}").read_text().strip()
    except OSError:
        return "n/a"


def _mac() -> str:
    r = subprocess.run(["ip", "link", "show"], capture_output=True, text=True)
    m = re.search(r"link/ether ([0-9a-f:]{17})", r.stdout)
    return m.group(1) if m else "n/a"


def _hw_identity() -> dict:
    return {
        "uuid":    _dmi("product_uuid").lower(),
        "serial":  _dmi("chassis_serial"),
        "product": _dmi("product_name"),
        "mac":     _mac(),
    }


def _uuid_fallback_fp(hw: dict) -> str:
    return hashlib.sha256(hw["uuid"].encode()).hexdigest()


def _read_tpm_ek() -> tuple[str, str]:
    ek_pem = STATE / "ek.pem"
    if not shutil.which("tpm2_flushcontext"):
        hw = _hw_identity()
        _emit("tpm2-tools not found — using UUID fingerprint", "warn")
        return _uuid_fallback_fp(hw), ""

    subprocess.run(["tpm2_flushcontext", "--transient-object"],
                   capture_output=True)

    for nv in ["0x01c00002", "0x01c0000a"]:
        r = subprocess.run(
            ["tpm2_getekcertificate", "--ek-certificate", str(ek_pem),
             "--nv-index", nv],
            capture_output=True,
        )
        if r.returncode == 0:
            data = ek_pem.read_bytes()
            fp = hashlib.sha256(data).hexdigest()
            cert_b64 = base64.b64encode(data).decode()
            _emit(f"TPM EK fingerprint: {fp[:16]}…")
            return fp, cert_b64

    # Transient fallback
    ctx = STATE / "ek.ctx"
    pub = STATE / "ek.pub"
    r1 = subprocess.run(
        ["tpm2_createek", "--ek-context", str(ctx),
         "--key-algorithm", "rsa", "--public", str(pub)],
        capture_output=True,
    )
    if r1.returncode != 0:
        hw = _hw_identity()
        _emit("No TPM available — using UUID fingerprint", "warn")
        return _uuid_fallback_fp(hw), ""

    data = pub.read_bytes()
    fp = hashlib.sha256(data).hexdigest()
    pub_b64 = base64.b64encode(data).decode()
    _emit(f"TPM EK public key fingerprint: {fp[:16]}…")
    return fp, pub_b64


def _detect_disks() -> list[dict]:
    disks = []
    sys_block = Path("/sys/block")
    if not sys_block.exists():
        return disks
    # Exclude loop, sr, nbd, dm devices
    exclude_prefixes = ("loop", "sr", "nbd", "dm", "ram")
    for entry in sorted(sys_block.iterdir()):
        name = entry.name
        if any(name.startswith(p) for p in exclude_prefixes):
            continue
        size_file = entry / "size"
        try:
            sectors = int(size_file.read_text().strip())
            size_gb = round(sectors * 512 / 1024**3, 1)
        except Exception:
            size_gb = 0
        # Skip very small devices (< 4 GB — likely the USB itself, but surface all)
        model = ""
        try:
            model = (entry / "device" / "model").read_text().strip()
        except OSError:
            pass
        disks.append({"dev": f"/dev/{name}", "size_gb": size_gb, "model": model})
    return disks


async def _run_blocking(fn, *args):
    return await asyncio.get_event_loop().run_in_executor(None, fn, *args)


def _download_iso(iso_url: str, dest: Path) -> None:
    _emit(f"Downloading ISO: {iso_url}")
    with httpx.Client(timeout=300, follow_redirects=True) as client:
        with client.stream("GET", iso_url) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))
            downloaded = 0
            last_pct = -1
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        pct = int(downloaded / total * 100)
                        if pct != last_pct and pct % 5 == 0:
                            _emit(f"Download: {pct}% ({downloaded // 1024 // 1024} MB / {total // 1024 // 1024} MB)")
                            last_pct = pct
    _emit(f"ISO downloaded: {dest} ({dest.stat().st_size // 1024 // 1024} MB)")


def _write_iso(iso_path: Path, dev: str) -> None:
    _emit(f"Writing ISO to {dev} …", "warn")
    block_size = 4 * 1024 * 1024  # 4 MB blocks
    total = iso_path.stat().st_size
    written = 0
    with open(iso_path, "rb") as src, open(dev, "wb") as dst:
        while True:
            chunk = src.read(block_size)
            if not chunk:
                break
            dst.write(chunk)
            written += len(chunk)
            if total:
                pct = int(written / total * 100)
                _emit(f"Write: {pct}%  ({written // 1024 // 1024} MB / {total // 1024 // 1024} MB)")
    subprocess.run(["sync"], check=True)
    _emit(f"Write complete — {dev} ready", "success")


# ── Pydantic models ───────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    role: str          # controlplane | worker-infra | worker-app
    target_disk: str   # /dev/sda


class RegistrationResult(BaseModel):
    machine_id: str
    iso_url: str
    config_url: str


# ── API routes ────────────────────────────────────────────────────────────────

@app.get("/api/system")
async def system_info():
    """Return hardware identity + available disks."""
    hw = await _run_blocking(_hw_identity)
    disks = await _run_blocking(_detect_disks)
    ip = ""
    r = subprocess.run(["ip", "-4", "addr", "show", "scope", "global"],
                       capture_output=True, text=True)
    m = re.search(r"inet (\S+)/", r.stdout)
    if m:
        ip = m.group(1)
    return {
        "hw": hw,
        "disks": disks,
        "ip": ip,
        "reg_url": REG_URL,
    }


@app.post("/api/provision")
async def provision(req: RegisterRequest):
    """
    Full ZTP provision flow — runs synchronously and streams progress via SSE.
    Returns registration result immediately; progress via /api/events.
    """
    asyncio.create_task(_provision_task(req.role, req.target_disk))
    return {"status": "started"}


@app.get("/api/events")
async def sse_events():
    """Server-Sent Events stream for progress updates."""
    async def generator():
        while True:
            try:
                data = await asyncio.wait_for(_progress_queue.get(), timeout=30.0)
                yield f"data: {data}\n\n"
            except asyncio.TimeoutError:
                yield "data: {\"msg\": \"heartbeat\", \"level\": \"ping\"}\n\n"
    return StreamingResponse(generator(), media_type="text/event-stream")


@app.get("/api/disks")
async def list_disks():
    disks = await _run_blocking(_detect_disks)
    return {"disks": disks}


async def _provision_task(role: str, target_disk: str):
    try:
        _emit("=== ITL Talos HardenedOS — ZTP Provision starting ===")

        # 1. Read hardware identity
        _emit("Reading hardware identity…")
        hw = await _run_blocking(_hw_identity)
        _emit(f"Hardware: {hw['product']}  UUID: {hw['uuid'][:8]}…")

        # 2. Read TPM EK
        _emit("Reading TPM Endorsement Key…")
        fp, cert_b64 = await _run_blocking(_read_tpm_ek)

        # 3. Register with service
        _emit(f"Registering with {REG_URL}…")
        payload = {
            "ek_fingerprint": fp,
            "ek_cert_b64":    cert_b64,
            "role":           role,
            "hw":             hw,
        }
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(f"{REG_URL}/api/v1/register", json=payload)
            resp.raise_for_status()
            result = resp.json()

        machine_id = result.get("machine_id", "unknown")
        iso_url    = result["iso_url"]
        config_url = result.get("config_url", "")
        _emit(f"Registered — machine_id: {machine_id}")
        _emit(f"ISO URL: {iso_url}")

        # Store result for frontend to poll
        (STATE / "result.json").write_text(json.dumps({
            "machine_id": machine_id,
            "iso_url":    iso_url,
            "config_url": config_url,
        }))

        # 4. Download ISO
        iso_path = STATE / "talos.iso"
        await _run_blocking(_download_iso, iso_url, iso_path)

        # 5. Write to disk
        await _run_blocking(_write_iso, iso_path, target_disk)

        _emit("=== Provisioning complete — ready to reboot ===", "success")
        (STATE / "done").write_text("ok")

    except Exception as exc:
        _emit(f"FATAL: {exc}", "error")
        (STATE / "error").write_text(str(exc))


@app.get("/api/status")
async def get_status():
    done_file  = STATE / "done"
    error_file = STATE / "error"
    result_file = STATE / "result.json"

    if error_file.exists():
        return {"phase": "error", "message": error_file.read_text()}
    if done_file.exists():
        result = {}
        if result_file.exists():
            result = json.loads(result_file.read_text())
        return {"phase": "done", **result}
    if (STATE / "result.json").exists():
        return {"phase": "writing"}
    return {"phase": "idle"}


@app.post("/api/reboot")
async def reboot():
    asyncio.create_task(_delayed_reboot())
    return {"status": "rebooting"}


async def _delayed_reboot():
    await asyncio.sleep(2)
    subprocess.run(["reboot"], check=False)


# ── Serve frontend ────────────────────────────────────────────────────────────
_STATIC = Path(__file__).parent / "static"
if _STATIC.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    html_file = Path(__file__).parent / "wizard.html"
    if html_file.exists():
        return HTMLResponse(html_file.read_text())
    return HTMLResponse("<h1>ITL Wizard loading…</h1>")
