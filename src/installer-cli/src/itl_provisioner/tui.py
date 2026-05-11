"""ANSI terminal helpers and banner rendering."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path


_TTY = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _TTY else text


def cyan(t: str) -> str:   return _c("1;36", t)
def green(t: str) -> str:  return _c("1;32", t)
def yellow(t: str) -> str: return _c("1;33", t)
def red(t: str) -> str:    return _c("1;31", t)
def bold(t: str) -> str:   return _c("1", t)


def log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"  [{ts}] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"  {yellow('[!]')} {msg}", flush=True)


def die(msg: str) -> None:
    """Print fatal error, wait for Enter, then drop to a shell."""
    print(f"\n  {red('[FATAL]')} {msg}\n", flush=True)
    print("  Press Enter to open a debug shell...", end="", flush=True)
    try:
        input()
    except Exception:
        pass
    os.execlp("/bin/sh", "/bin/sh")


def _get_ip() -> str:
    r = subprocess.run(
        ["ip", "-4", "addr", "show", "scope", "global"],
        capture_output=True, text=True,
    )
    m = re.search(r"inet (\S+)/", r.stdout)
    return m.group(1) if m else ""


def banner(subtitle: str = "", reg_url: str = "") -> None:
    os.system("clear 2>/dev/null || true")
    print(cyan("  ╔══════════════════════════════════════════════════════╗"))
    print(cyan("  ║") + bold("   ITlusions — Talos HardenedOS Onboarder v1.0      ") + cyan("║"))
    if subtitle:
        label = f"  {subtitle:<50}"
        print(cyan("  ║") + label + cyan("║"))
    print(cyan("  ╚══════════════════════════════════════════════════════╝"))
    _ip = _get_ip()
    try:
        kernel = os.uname().release
    except AttributeError:
        kernel = "n/a"
    print(f"\n  Kernel  : {bold(kernel)}")
    print(f"  IP      : {bold(_ip or 'not configured')}")
    if reg_url:
        print(f"  Reg URL : {bold(reg_url)}")
    print()
