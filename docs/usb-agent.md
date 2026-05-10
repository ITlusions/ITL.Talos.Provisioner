# USB Agent

The USB agent is a bootable Alpine Linux ISO that runs on bare-metal hardware and drives the full Talos node provisioning flow — either online (ZTP) or offline (airgapped).

---

## Building the ISO

### Prerequisites

- Docker (Linux containers)
- PowerShell (Windows) or bash (Linux/macOS)

### Windows (PowerShell)

```powershell
$date    = Get-Date -Format "yyyyMMdd"
$distDir = "dist"
New-Item -ItemType Directory -Force $distDir | Out-Null

docker build `
  --build-arg ALPINE_RELEASE=3.21.3 `
  --build-arg ITL_REG_URL=https://reg.itlusions.com `
  --build-arg ITL_ROLE=worker-app `
  --output "type=local,dest=$distDir" `
  -f usb-agent/Dockerfile.usb-builder `
  usb-agent

Rename-Item "$distDir\usb-agent.iso" "itl-talos-onboarder-$date.iso"
```

### Linux / macOS

```bash
cd usb-agent
./build-usb.sh
```

### Build args

| Arg | Default | Description |
|-----|---------|-------------|
| `ALPINE_RELEASE` | `3.21.3` | Alpine Linux point release |
| `ITL_REG_URL` | `https://reg.itlusions.com` | Registration Service URL baked into the ISO |
| `ITL_ROLE` | `worker-app` | Default node role shown in GRUB menu |

---

## Writing to USB

```bash
# Linux
dd if=dist/itl-talos-onboarder-$(date +%Y%m%d).iso of=/dev/sdX bs=4M status=progress sync

# Windows (Rufus or PowerShell with admin)
# Use Rufus in DD mode — do NOT use ISO mode
```

The ISO is hybrid (BIOS + UEFI) — boots from USB on any x86-64 machine.

---

## Testing with Hyper-V

The `create-test-vm.ps1` script creates a Gen2 (UEFI) Hyper-V VM and boots it from the ISO:

```powershell
.\usb-agent\create-test-vm.ps1
```

To rebuild and hot-swap the ISO into a running test VM:

```powershell
$VMName = "ITL-Alpine-USB-Test"
$outIso = "dist\itl-talos-onboarder-$(Get-Date -Format yyyyMMdd).iso"

Stop-VM $VMName -Force -TurnOff -ErrorAction SilentlyContinue
Set-VMDvdDrive -VMName $VMName -Path $null

# ... rebuild ISO ...

$dvd = Add-VMDvdDrive -VMName $VMName -Path $outIso -Passthru
Set-VMFirmware $VMName -FirstBootDevice $dvd
Start-VM $VMName
vmconnect localhost $VMName
```

---

## Provisioning modes

### ZTP (online)

Default. The wizard contacts the Registration Service, registers the machine, downloads the Talos ISO for the selected role, writes it to the target disk, and reboots.

Kernel arg: `itl.mode=ztp` (or omit — this is the default)

### Offline (airgapped)

Activated by `itl.mode=offline`, the environment variable `ITL_OFFLINE=yes`, or automatically when the Registration Service is unreachable and `/itl/talos.iso` is found on the USB.

There are three sub-modes with different security properties:

| | Simple file-drop | Engineer wizard (online) | Admin API bundle |
|--|------------------|--------------------------|-----------------|
| Talos ISO installed | Yes | Yes | Yes |
| MachineConfig applied | If you provide it | Yes | Yes |
| Registered in Registration Service | No | Yes (auto) | Yes (pre-registered) |
| TPM EK verified | No | Yes (by service) | Yes (by service) |
| Enrollment CA cert issued | No | Yes (30-day, EK-bound) | Yes (30-day, EK-bound) |
| Admin token required | No | No | Yes |
| `POST /enroll` called automatically | No | Yes (on Talos boot) | Yes (on Talos boot) |
| Use for | Labs, testing | Field deployments, engineer-driven | Pre-provisioned fleet |

---

#### Simple file-drop

The quickest way to get Talos on a disk. Copy files onto any partition of the USB drive under `/itl/`:

| File | Required | How to get it |
|------|----------|---------------|
| `/itl/talos.iso` | Yes | Download from [ITL.Talos.HardenedOS releases](https://github.com/ITlusions/ITL.Talos.HardenedOS/releases) |
| `/itl/machineconfig.yaml` | No | Generate with `talosctl gen config` or copy from an existing node |

Boot the USB. The wizard finds `/itl/talos.iso`, skips network registration, writes the ISO to disk, and reboots. If `machineconfig.yaml` is present it is written to the EFI partition for Talos to pick up on first boot.

> **No TPM attestation or enrollment CA cert is involved.** The machine will not appear in the Registration Service. This is intentional for labs and manual workflows — use one of the two approaches below for production.

---

#### Engineer wizard — register while online, deploy offline

This is the recommended approach for field engineers who want to register a machine once (while it has network access) and then deploy it later without needing the Registration Service to be reachable.

**Flow**:

```mermaid
sequenceDiagram
    participant E as Engineer
    participant USB as USB Agent
    participant REG as Registration Service
    participant T as Talos (first boot)

    E->>USB: Boot machine from USB (with network)
    USB->>USB: Read TPM EK + SMBIOS
    USB->>REG: POST /api/v1/register (EK material)
    REG-->>USB: machine_id, role, iso_url
    USB->>REG: POST /api/v1/machines/{id}/request-cert (EK re-presented)
    REG-->>USB: enrollment_cert_pem + key + CA cert
    USB->>USB: Download Talos ISO
    USB->>USB: Write ISO to disk
    USB->>EFI: Write enrollment.crt + enrollment.key + enrollment-ca.crt
    USB->>EFI: Write registration.json
    USB->>USB: Reboot into Talos
    T->>EFI: Read enrollment.crt + key (from EFI /itl/)
    T->>T: tpm-cert-check.sh validates cert chain + EK binding
    T->>REG: POST /api/v1/machines/enroll (cert + nonce signature)
    REG-->>T: Machine attested
```

No admin token is required. The machine's TPM EK material is the authentication credential for cert issuance. The issued cert is bound to the machine's EK fingerprint via a URI SAN (`urn:itl:ek:<fingerprint>`) so the node extension verifies the cert belongs to this specific TPM before sending it.

The `tpm-register.sh` wizard handles this automatically:

1. Registers the machine via `POST /register`
2. Immediately requests an enrollment cert via `POST /machines/{id}/request-cert`
3. Saves `enrollment.crt`, `enrollment.key`, `enrollment-ca.crt` to the EFI partition
4. On Talos first boot, `tpm-attest.sh` finds the certs and self-enrolls

If the cert request fails (network error, service unavailable), the wizard logs a warning and continues — the machine will fall back to standard TPM attestation via `POST /attest`.

---

#### Admin API bundle (pre-provisioned fleet)

Generates a complete offline bundle from the Registration Service — requires an admin token. The bundle is baked into the USB ISO. Use for large deployments where machines are pre-configured before they reach the field.

```bash
# 1. Pre-register and approve the machine
curl -X POST -H "Authorization: Bearer $ITL_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"role":"worker-app","hostname":"itl-worker-01"}' \
  http://localhost:8080/api/v1/machines/<machine_id>/approve

# 2. Download the offline bundle (includes ISO URL, machineconfig, enrollment cert)
curl -H "Authorization: Bearer $ITL_ADMIN_TOKEN" \
  http://localhost:8080/api/v1/machines/<machine_id>/offline-bundle \
  -o bundle.json

# 3. Build a USB ISO with the bundle baked in
./usb-agent/build-usb-offline.sh bundle.json
```

The resulting ISO contains the Talos role ISO, MachineConfig, and enrollment cert — no network required at provisioning time.



### Shell (debug)

`itl.mode=shell` — wizard exits immediately and drops to an Alpine shell. Useful for debugging.

---

## Wizard internals

`wizard.py` is a pure Python 3 script with no third-party dependencies (uses only stdlib + `tpm2-tools` via subprocess). It:

1. Reads kernel args from `/proc/cmdline`
2. Reads TPM EK cert via `tpm2_getekcertificate` (or falls back to EK public key)
3. Reads SMBIOS identity (UUID, MAC, serial, product) via `dmidecode` / `/sys`
4. Registers with the Registration Service (`POST /api/v1/register`)
5. Downloads the role Talos ISO to RAM
6. Auto-detects or prompts for target disk
7. Writes ISO via `dd`
8. Reboots

On error it drops to a debug shell.
