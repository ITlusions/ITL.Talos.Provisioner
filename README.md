# ITL.Talos.Onboarder

Zero-touch provisioning (ZTP) platform for [ITL Talos HardenedOS](https://github.com/ITlusions/ITL.Talos.HardenedOS) nodes.

A bare-metal machine boots from the USB agent ISO, identifies itself via TPM EK fingerprint and SMBIOS hardware identity, registers with the Registration Service, downloads a role-specific Talos ISO, writes it to disk, and reboots. Talos then fetches its one-time `MachineConfig` from the same service.

Airgapped (offline) provisioning is fully supported — no network required after the admin prepares an offline bundle.

---

## Repository layout

```
ITL.Talos.Onboarder/
├── docker-compose.yml          # Production stack (registration + Caddy TLS proxy)
├── Caddyfile                   # Caddy reverse proxy config (auto TLS via Let's Encrypt)
├── .env.example                # Required environment variables
│
├── usb-agent/                  # Alpine Linux USB boot image
│   ├── Dockerfile.usb-builder  # Docker build → bootable ISO output
│   ├── wizard.py               # Python ZTP wizard (runs on the target machine)
│   ├── register.sh             # Shell fallback registration script
│   ├── mkimg.itl.sh            # Alpine mkimage profile
│   ├── genapkovl-itl.sh        # Alpine overlay generator (injects wizard + config)
│   ├── build-usb.sh            # Build ISO (online)
│   ├── build-usb-offline.sh    # Build ISO (offline / airgapped)
│   └── create-test-vm.ps1      # Hyper-V test VM helper
│
└── registration/               # FastAPI Registration Service
    ├── Dockerfile
    ├── pyproject.toml
    └── src/registration/
        ├── main.py             # FastAPI app, all endpoints
        ├── models.py           # SQLModel ORM + Pydantic schemas
        ├── config_generator.py # Talos MachineConfig generator
        ├── enrollment_ca.py    # Enrollment PKI (offline self-enrollment)
        └── tpm_verifier.py     # TPM EK certificate verification
```

---

## How it works

### Online / ZTP flow

```
bare-metal machine
      │
      ▼
  Boot USB ISO
      │  Alpine Linux, wizard.py auto-starts
      ▼
  Read TPM EK cert + SMBIOS identity
      │
      ▼
  POST /api/v1/register  ──►  Registration Service
      │                            │
      │                       creates Machine record
      │                       issues one-time config token
      │                       returns: role ISO URL + config URL
      ▼
  Download Talos ISO  (role: controlplane / worker-infra / worker-app)
      │
      ▼
  dd ISO → target disk
      │
      ▼
  Reboot into Talos
      │  kernel arg: talos.config=https://reg.itlusions.com/api/v1/config/<token>
      ▼
  GET /api/v1/config/<token>  ──►  Registration Service
      │                            │
      │                       returns machine-specific MachineConfig YAML
      │                       token is consumed (single-use)
      ▼
  Talos applies config, joins cluster
      │
      ▼
  POST /api/v1/attest  ──►  Registration Service
      │                            marks machine as attested
      ▼
  Node online
```

### Offline / airgapped flow

An admin pre-generates an **offline bundle** for a specific machine:

```
Admin: GET /api/v1/machines/{id}/offline-bundle
            → returns: ISO URL, one-time config token, enrollment cert + key
            → build-usb-offline.sh embeds these into a USB image

Target machine boots offline USB
            → reads TPM receipt (written to EFI partition)
            → writes machineconfig.yaml to EFI partition
            → reboots into Talos (no network registration required)

On first Talos boot:
  POST /api/v1/machines/enroll  (cert-based, no admin token)
            → Enrollment CA verifies cert chain + nonce signature
            → machine is registered and attested in one step
```

---

## Registration Service API

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/api/v1/register` | none | USB agent registers a new machine |
| `POST` | `/api/v1/attest` | none | Talos extension attests on first boot |
| `GET` | `/api/v1/config/{token}` | none | One-time MachineConfig delivery |
| `POST` | `/api/v1/machines/enroll` | cert | Offline cert-based self-enrollment |
| `GET` | `/api/v1/machines` | admin | List all machines |
| `POST` | `/api/v1/machines/{id}/approve` | admin | Approve pending machine, assign role + hostname |
| `GET` | `/api/v1/machines/{id}/offline-bundle` | admin | Generate offline USB bundle payload |
| `POST` | `/api/v1/machines/import` | admin | Import machine from offline TPM receipt |
| `GET` | `/healthz` | none | Liveness probe |

Admin endpoints require `Authorization: Bearer <ITL_ADMIN_TOKEN>`.

---

## Node roles

| Role | Description |
|------|-------------|
| `controlplane` | Talos control-plane node (etcd + API server) |
| `worker-infra` | Infrastructure workloads (ingress, monitoring, storage) |
| `worker-app` | Application workloads |

---

## Quick start

### 1. Configure

```bash
cp .env.example .env
# Set ITL_ADMIN_TOKEN (openssl rand -hex 32)
# Set ITL_SERVICE_URL to your public hostname
```

### 2. Start the stack

```bash
docker compose up -d
```

Caddy auto-provisions a Let's Encrypt TLS certificate for the domain in `Caddyfile`.

### 3. Build the USB agent ISO

```powershell
# Windows (PowerShell)
$date = Get-Date -Format "yyyyMMdd"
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

```bash
# Linux / macOS
cd usb-agent
./build-usb.sh
```

### 4. Write ISO to USB

```bash
dd if=dist/itl-talos-onboarder-$(date +%Y%m%d).iso of=/dev/sdX bs=4M status=progress
```

### 5. Boot and provision

Insert the USB drive in the target machine and boot from it. The wizard starts automatically and handles the full ZTP flow.

---

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ITL_SERVICE_URL` | `https://reg.itlusions.com` | Public URL of the Registration Service |
| `ITL_ISO_BASE_URL` | GitHub Releases | Base URL for Talos role ISOs |
| `ITL_ADMIN_TOKEN` | *required* | Bearer token for admin endpoints |
| `ITL_DB_URL` | SQLite | SQLAlchemy database URL |
| `ITL_CONFIG_CACHE_DIR` | `/var/lib/itl-reg/configs` | Path to cached Talos base configs |
| `ITL_ENROLLMENT_CA_DIR` | `/var/lib/itl-reg/ca` | Enrollment CA key material |
| `ITL_ENROLLMENT_CERT_DAYS` | `30` | Validity period for offline enrollment certs |

USB agent kernel args (set at build time or in GRUB menu):

| Arg | Description |
|-----|-------------|
| `itl.reg_url` | Registration Service URL |
| `itl.role` | Default node role |
| `itl.mode` | `ztp` (default) / `offline` / `shell` |
| `itl.target_disk` | Target disk device (auto-detected if omitted) |
| `itl.auto_confirm` | `yes` to skip confirmation prompts |

---

## Machine lifecycle

```
pending_approval  →  registered  →  attested
                  ↘
                   rejected
```

A machine enters `pending_approval` after calling `/register`. An admin must call `/approve` (or the machine self-approves via the offline cert enrollment path). After the one-time config token is consumed and `/attest` is called successfully the machine reaches `attested`.

---

## Related repositories

| Repo | Description |
|------|-------------|
| [ITL.Talos.HardenedOS](https://github.com/ITlusions/ITL.Talos.HardenedOS) | Talos Linux base images + CI/CD |
| [ITL.Talos.Flavors](https://github.com/ITlusions/ITL.Talos.Flavors) | Role-specific Talos machineconfig templates |
| [ITL.Talos.NetBoot](https://github.com/ITlusions/ITL.Talos.NetBoot) | iPXE netboot server |
| [ITL.Talos.Agent](https://github.com/ITlusions/ITL.Talos.Agent) | In-cluster Talos management agent |
