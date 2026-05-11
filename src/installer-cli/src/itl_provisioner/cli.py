"""itl-provision — ITL Talos HardenedOS Node Provisioner CLI.

Commands
--------
  itl-provision run          Full interactive wizard (default on USB boot)
  itl-provision detect       Detect and print hardware info
  itl-provision register     Register this node with the provisioning service
  itl-provision download     Download Talos ISO from provisioning service
  itl-provision write        Write a local ISO to a disk
"""
from __future__ import annotations

import json
import os
import select as _sel
import sys
import time
from pathlib import Path

import click

from .config import Config
from .hardware import detect_gpus, detect_disks, disk_size_str, hw_identity, read_tpm_ek
from .network import get_ip, setup_network
from .profiles import PROFILES, ROLES, recommend_profile, recommend_role
from .provision import (
    download_iso, find_offline_iso, inject_config_url, register, write_iso,
)
from .tui import banner, bold, cyan, die, green, log, red, warn, yellow


# ── Shared context ────────────────────────────────────────────────────────────
pass_cfg = click.make_pass_decorator(Config, ensure=True)


@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """ITlusions — Talos HardenedOS Node Provisioner."""
    ctx.ensure_object(Config)
    if ctx.invoked_subcommand is None:
        # Default: full wizard (USB boot scenario)
        ctx.invoke(run)


# ── itl-provision detect ──────────────────────────────────────────────────────
@cli.command()
@click.option("--json", "as_json", is_flag=True, help="Output JSON")
@pass_cfg
def detect(cfg: Config, as_json: bool) -> None:
    """Detect hardware: identity, GPUs, disks, network."""
    hw    = hw_identity()
    gpus  = detect_gpus()
    disks = detect_disks()
    ip    = get_ip()

    if as_json:
        click.echo(json.dumps({
            "hw": hw, "gpus": gpus, "disks": disks, "ip": ip,
        }, indent=2))
        return

    banner("Hardware Detection", reg_url=cfg.reg_url)
    click.echo(f"  {'Product':<14}: {hw['product']}")
    click.echo(f"  {'UUID':<14}: {hw['uuid']}")
    click.echo(f"  {'Serial':<14}: {hw['serial']}")
    click.echo(f"  {'MAC':<14}: {hw['mac']}")
    click.echo(f"  {'IP':<14}: {ip or 'not configured'}")
    click.echo()
    if gpus:
        click.echo(f"  {bold('GPUs')}:")
        for g in gpus:
            click.echo(f"    {g['name']}  (vendor {g['vendor_id']}  device {g['device_id']})")
    else:
        click.echo(f"  {yellow('No discrete GPU detected')}")
    click.echo()
    if disks:
        click.echo(f"  {bold('Disks')}:")
        for d in disks:
            model = f"  {d['model']}" if d['model'] else ""
            click.echo(f"    {d['dev']:<16}  {d['size_gb']:>6.1f} GB{model}")
    else:
        click.echo(f"  {yellow('No block devices found')}")


# ── itl-provision register ────────────────────────────────────────────────────
@cli.command()
@click.option("--role",    default="", help="Node role (overrides auto-detect)")
@click.option("--profile", default="", help="OS profile ID (overrides auto-detect)")
@click.option("--reg-url", default="", help="Registration service URL")
@click.option("--json", "as_json", is_flag=True, help="Print response as JSON")
@pass_cfg
def register_node(cfg: Config, role: str, profile: str, reg_url: str, as_json: bool) -> None:
    """Register this node with the provisioning service."""
    url      = reg_url or cfg.reg_url
    hw       = hw_identity()
    gpus     = detect_gpus()
    ek_fp, ek_cert = read_tpm_ek(cfg.state_dir)

    role_val = role or recommend_role(gpus)[0]
    prof_id  = profile or recommend_profile(gpus, role_val)[0]
    if prof_id not in PROFILES:
        raise click.BadParameter(f"Unknown profile '{prof_id}'. Choices: {', '.join(PROFILES)}")
    prof = PROFILES[prof_id]

    resp = register(url, hw, ek_fp, ek_cert, role_val, gpus, prof)

    if as_json:
        click.echo(json.dumps(resp, indent=2))
    else:
        click.echo(f"\n  {green('Registration successful')}")
        click.echo(f"  Machine ID : {resp.get('machine_id', '?')}")
        click.echo(f"  ISO URL    : {resp.get('iso_url', '?')}")
        click.echo(f"  Config URL : {resp.get('config_url', '?')}")


# ── itl-provision download ────────────────────────────────────────────────────
@cli.command()
@click.argument("url")
@click.option("--dest", default="/tmp/itl/talos.iso", show_default=True,
              help="Destination path for the ISO")
@pass_cfg
def download(cfg: Config, url: str, dest: str) -> None:
    """Download Talos ISO from URL with a progress bar."""
    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    download_iso(url, dest_path)


# ── itl-provision write ───────────────────────────────────────────────────────
@cli.command()
@click.argument("iso")
@click.argument("target")
@click.option("--yes", is_flag=True, help="Skip confirmation prompt")
def write(iso: str, target: str, yes: bool) -> None:
    """Write ISO to a block device.

    ISO    — path to the ISO file\n
    TARGET — block device, e.g. /dev/sda
    """
    iso_path = Path(iso)
    if not iso_path.exists():
        raise click.BadParameter(f"ISO not found: {iso}")
    if not Path(target).is_block_device():
        raise click.BadParameter(f"Not a block device: {target}")
    if not yes:
        click.confirm(
            f"This will ERASE all data on {target} ({disk_size_str(target)}). Continue?",
            abort=True,
        )
    write_iso(iso_path, target)


# ── itl-provision run (full wizard) ──────────────────────────────────────────
@cli.command()
@click.option("--role",         default="", envvar="ITL_ROLE",         help="Skip role selection")
@click.option("--profile",      default="", envvar="ITL_PROFILE",      help="Skip profile selection")
@click.option("--disk",         default="", envvar="ITL_TARGET_DISK",  help="Skip disk selection")
@click.option("--reg-url",      default="", envvar="ITL_REG_URL",      help="Registration URL")
@click.option("--auto-confirm", is_flag=True, envvar="ITL_AUTO_CONFIRM", help="Skip confirmation prompt")
@click.option("--offline",      is_flag=True, help="Offline mode — scan USB for talos.iso")
@click.option("--shell",        is_flag=True, help="Drop to shell immediately")
@pass_cfg
def run(
    cfg:          Config,
    role:         str,
    profile:      str,
    disk:         str,
    reg_url:      str,
    auto_confirm: bool,
    offline:      bool,
    shell:        bool,
) -> None:
    """Full interactive provisioning wizard (5 steps)."""
    if shell or cfg.mode == "shell":
        log("Shell mode. Run 'itl-provision run' to restart.")
        os.execlp("/bin/sh", "/bin/sh")

    effective_url = reg_url or cfg.reg_url

    # ── Step 1: Hardware Detection ────────────────────────────────────────────
    banner("Step 1 — Hardware Detection", reg_url=effective_url)
    setup_network()
    gpus  = detect_gpus()
    disks = detect_disks()
    hw    = hw_identity()

    log(f"Product : {hw['product']}")
    log(f"UUID    : {hw['uuid']}")
    log(f"MAC     : {hw['mac']}")
    log(f"IP      : {get_ip() or 'not configured'}")
    if gpus:
        log(f"GPUs    : {', '.join(g['name'] for g in gpus)}")
    else:
        warn("No discrete GPU detected")

    input(f"\n  {bold('Press Enter to continue...')}  ")

    # ── Step 2a: Role selection ───────────────────────────────────────────────
    effective_role = role or cfg.role
    if not effective_role:
        effective_role = _select_role(gpus, offline)

    mode = "offline" if offline or cfg.mode == "offline" else "ztp"

    # ── Step 2b: Profile selection ────────────────────────────────────────────
    effective_profile_id = profile or cfg.get("ITL_PROFILE", default="")
    if not effective_profile_id:
        effective_profile = _select_profile(gpus, effective_role)
    else:
        if effective_profile_id not in PROFILES:
            die(f"Unknown profile '{effective_profile_id}'")
        effective_profile = PROFILES[effective_profile_id]

    # ── Step 2c: Disk selection ───────────────────────────────────────────────
    effective_disk = disk or cfg.target_disk
    if not effective_disk:
        effective_disk = _select_disk(disks)
    if not effective_disk:
        die("No target disk selected.")

    # ── Step 3: Confirm ───────────────────────────────────────────────────────
    _confirm(
        role=effective_role,
        mode=mode,
        target=effective_disk,
        hw=hw,
        gpus=gpus,
        profile=effective_profile,
        reg_url=effective_url,
        auto=auto_confirm or cfg.auto_confirm,
    )

    # ── Step 4: Provision ─────────────────────────────────────────────────────
    banner("Step 4 — Provisioning", reg_url=effective_url)
    state_dir  = cfg.state_dir
    machine_id = ""
    config_url = ""

    if mode == "offline":
        iso_path = find_offline_iso()
    else:
        ek_fp, ek_cert = read_tpm_ek(state_dir)
        resp = register(
            effective_url, hw, ek_fp, ek_cert,
            effective_role, gpus, effective_profile,
        )
        machine_id = resp.get("machine_id", "")
        config_url = resp.get("config_url", "")
        iso_url    = resp.get("iso_url", "")
        if not iso_url:
            die(f"Registration returned no iso_url. Response: {resp}")
        iso_path = state_dir / "talos.iso"
        download_iso(iso_url, iso_path)
        if config_url:
            inject_config_url(iso_path, config_url, state_dir)
        else:
            warn("No config_url — Talos will boot in maintenance mode")

    write_iso(iso_path, effective_disk)

    # ── Step 5: Done ─────────────────────────────────────────────────────────
    banner("Step 5 — Done", reg_url=effective_url)
    click.echo(green("  ╔══════════════════════════════════════════════════════╗"))
    click.echo(green("  ║              Node provisioned successfully!          ║"))
    click.echo(green("  ╚══════════════════════════════════════════════════════╝"))
    click.echo()
    if machine_id:
        click.echo(f"  {bold('Machine ID:')}   {machine_id}")
    if config_url:
        click.echo(f"  {bold('Config URL:')}   {config_url}")
    click.echo()
    click.echo("  Remove the USB drive before the node reboots.")
    click.echo("  Talos will start and fetch its MachineConfig automatically.")
    click.echo()

    try:
        for i in range(10, 0, -1):
            print(f"\r  Rebooting in {i}s... (press Enter to reboot now)  ",
                  end="", flush=True)
            if _sel.select([sys.stdin], [], [], 1)[0]:
                sys.stdin.readline()
                break
    except Exception:
        time.sleep(10)

    click.echo()
    os.system("reboot")


# ── Interactive helpers ───────────────────────────────────────────────────────
def _select_role(gpus: list[dict], offline: bool) -> str:
    rec_role, rec_reason = recommend_role(gpus)
    menu = list(ROLES.items())
    if offline:
        return "worker-app"

    while True:
        banner("Step 2 — Select Node Role")
        if gpus:
            click.echo(f"  {cyan('GPU detected:')} {', '.join(g['name'] for g in gpus[:3])}")
        else:
            click.echo(f"  {yellow('No discrete GPU detected')}")
        click.echo(f"  {bold('Recommended:')} {ROLES.get(rec_role, ('?','?','?','?'))[2]}  "
                   f"{yellow(f'({rec_reason})')}\n")
        click.echo(bold("  Node role:\n"))

        for i, (key, (_, _, label, note)) in enumerate(menu, 1):
            marker = green(" *") if key == rec_role else "  "
            click.echo(f"  {marker} {bold(str(i))})  {label:<36}  {yellow(note)}")

        click.echo(f"\n  {yellow('*')} = recommended\n")
        raw = click.prompt(
            f"  Choice [1-{len(menu)}, default = recommended]",
            default="", show_default=False,
        ).strip()

        if not raw:
            return rec_role
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(menu):
                return menu[idx][0]
        except ValueError:
            if raw in ROLES:
                return raw
        warn(f"Invalid choice '{raw}'")


def _select_profile(gpus: list[dict], role: str) -> dict:
    rec_id, rec_reason = recommend_profile(gpus, role)
    menu = list(PROFILES.items())

    while True:
        banner("Step 2 — Select OS Profile")
        click.echo(f"  {bold('Recommended:')} {PROFILES[rec_id]['label']}  "
                   f"{yellow(f'({rec_reason})')}\n")
        click.echo(bold("  OS Profile:\n"))

        for i, (pid, p) in enumerate(menu, 1):
            marker = green(" *") if pid == rec_id else "  "
            exts   = f"  +{', '.join(p['extensions'])}" if p["extensions"] else ""
            click.echo(f"  {marker} {bold(str(i))})  {p['label']:<42}  {yellow(exts)}")
            click.echo(f"       {p['description']}")

        click.echo(f"\n  {yellow('*')} = recommended\n")
        raw = click.prompt(
            f"  Choice [1-{len(menu)}, default = recommended]",
            default="", show_default=False,
        ).strip()

        if not raw:
            return PROFILES[rec_id]
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(menu):
                return menu[idx][1]
        except ValueError:
            if raw in PROFILES:
                return PROFILES[raw]
        warn(f"Invalid choice '{raw}'")


def _select_disk(disks: list[dict]) -> str:
    if not disks:
        return click.prompt("  Enter target disk device (e.g. /dev/sda)").strip()

    banner("Step 2 — Select Target Disk")
    click.echo(bold("  Available disks:\n"))
    for i, d in enumerate(disks, 1):
        model = f"  {d['model']}" if d['model'] else ""
        click.echo(f"  {bold(str(i))})  {d['dev']:<16}  {d['size_gb']:>6.1f} GB{model}")
    click.echo()

    while True:
        raw = click.prompt(f"  Choice [1-{len(disks)}] or device path").strip()
        if raw.startswith("/dev/"):
            return raw
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(disks):
                return disks[idx]["dev"]
        except ValueError:
            pass
        warn(f"Invalid choice '{raw}'")


def _confirm(
    role: str, mode: str, target: str, hw: dict,
    gpus: list[dict], profile: dict, reg_url: str, auto: bool,
) -> None:
    banner("Step 3 — Confirm Provisioning")
    size        = disk_size_str(target)
    gpu_str     = ", ".join(g["name"] for g in gpus) if gpus else "none"
    prof_exts   = ", ".join(profile["extensions"]) if profile["extensions"] else "none"
    width       = 52
    rows = [
        ("Role",        role),
        ("Mode",        mode),
        ("Profile",     profile["label"][:38]),
        ("Extensions",  prof_exts[:38]),
        ("Target disk", f"{target}  ({size})"),
        ("Product",     hw["product"][:38]),
        ("UUID",        hw["uuid"][:38]),
        ("MAC",         hw["mac"]),
        ("GPU",         gpu_str[:38]),
        ("Reg URL",     reg_url[:38]),
    ]
    click.echo("  \u250c" + "\u2500" * width + "\u2510")
    for label, value in rows:
        line = f"  {label:<14}: {value}"
        click.echo(f"  \u2502 {line:<{width-2}} \u2502")
    click.echo("  \u251c" + "\u2500" * width + "\u2524")
    click.echo("  \u2502 " + red(f"{'ALL DATA ON TARGET DISK WILL BE ERASED':<{width-2}}") + " \u2502")
    click.echo("  \u2514" + "\u2500" * width + "\u2518\n")

    if not Path(target).is_block_device():
        die(f"Device {target!r} is not a block device.")

    if auto:
        log("Auto-confirmed.")
        return

    answer = click.prompt("  Type 'yes' to provision, anything else to abort").strip()
    if answer != "yes":
        log("Aborted by operator.")
        os.execlp("/bin/sh", "/bin/sh")


if __name__ == "__main__":
    cli()
