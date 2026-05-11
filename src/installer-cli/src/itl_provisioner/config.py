"""Runtime configuration: kernel args, /etc/itl/reg.conf, environment."""
from __future__ import annotations

import os
from pathlib import Path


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


def _load_conf(path: str = "/etc/itl/reg.conf") -> dict[str, str]:
    conf: dict[str, str] = {}
    try:
        for line in Path(path).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                conf[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return conf


class Config:
    """Merged view of env vars, /etc/itl/reg.conf, and kernel cmdline args."""

    def __init__(self) -> None:
        self._kargs = _cmdline()
        self._conf  = _load_conf()

    def get(self, env_key: str, karg_key: str = "", default: str = "") -> str:
        return (
            os.environ.get(env_key)
            or self._conf.get(env_key)
            or (self._kargs.get(karg_key) if karg_key else "")
            or default
        )

    @property
    def reg_url(self) -> str:
        return self.get("ITL_REG_URL", "itl.reg_url", "https://reg.itlusions.com")

    @property
    def role(self) -> str:
        return self.get("ITL_ROLE", "itl.role")

    @property
    def mode(self) -> str:
        return self.get("ITL_MODE", "itl.mode")

    @property
    def auto_confirm(self) -> bool:
        return self.get("ITL_AUTO_CONFIRM", "itl.auto_confirm").lower() == "yes"

    @property
    def target_disk(self) -> str:
        return self.get("ITL_TARGET_DISK", "itl.target_disk")

    @property
    def state_dir(self) -> Path:
        d = Path(self.get("ITL_STATE_DIR", default="/tmp/itl"))
        d.mkdir(parents=True, exist_ok=True)
        return d
