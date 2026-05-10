# ITL.Talos.Onboarder

Zero-touch provisioning (ZTP) platform for [ITL Talos HardenedOS](https://github.com/ITlusions/ITL.Talos.HardenedOS) nodes.

A bare-metal machine boots from the USB agent ISO, identifies itself via TPM EK fingerprint and SMBIOS hardware identity, registers with the Registration Service, downloads a role-specific Talos ISO, writes it to disk, and reboots. Talos then fetches its one-time `MachineConfig` from the same service.

Airgapped (offline) provisioning is fully supported — no network required after the admin prepares an offline bundle.

---

## Documentation

| Doc | Description |
|-----|-------------|
| [docs/architecture.md](docs/architecture.md) | Component overview, state machines, security model |
| [docs/usb-agent.md](docs/usb-agent.md) | Build, write, and test the USB boot ISO |
| [docs/registration-service.md](docs/registration-service.md) | Full API reference and configuration |
| [docs/kubernetes.md](docs/kubernetes.md) | Production deployment with Traefik ingress + TLS |

---

## Repository layout

```
ITL.Talos.Onboarder/
├── docker-compose.yml          # Local development stack (HTTP, no TLS)
├── Caddyfile                   # Reference config for standalone TLS proxy
├── .env.example                # Required environment variables
├── docs/                       # Documentation
│   ├── architecture.md
│   ├── usb-agent.md
│   ├── registration-service.md
│   └── kubernetes.md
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

```mermaid
sequenceDiagram
    participant HW as Bare-metal machine
    participant USB as USB Agent (Alpine ISO)
    participant REG as Registration Service
    participant TALOS as Talos node

    HW->>USB: boot
    USB->>USB: read TPM EK cert + SMBIOS identity
    USB->>REG: POST /api/v1/register
    REG-->>USB: machine_id, iso_url, config_url (one-time token)
    USB->>USB: download Talos role ISO
    USB->>HW: dd ISO → disk
    USB->>HW: reboot (talos.config=TOKEN)
    TALOS->>REG: GET /api/v1/config/TOKEN
    REG-->>TALOS: MachineConfig YAML (token consumed)
    TALOS->>TALOS: apply config, join cluster
    TALOS->>REG: POST /api/v1/attest
    REG-->>TALOS: 200 OK → node attested
```

### Offline / airgapped flow

An admin pre-generates an **offline bundle** for a specific machine:

```mermaid
sequenceDiagram
    participant ADM as Admin
    participant REG as Registration Service
    participant USB as Offline USB ISO
    participant TALOS as Talos node

    ADM->>REG: GET /api/v1/machines/{id}/offline-bundle
    REG-->>ADM: iso_url, config token, enrollment cert + key
    ADM->>USB: build-usb-offline.sh (embeds bundle)
    USB->>TALOS: boot (no network required)
    TALOS->>TALOS: reads TPM receipt from EFI partition
    TALOS->>TALOS: writes machineconfig.yaml to EFI partition
    TALOS->>TALOS: reboot into Talos
    TALOS->>REG: POST /api/v1/machines/enroll (cert + nonce sig)
    REG-->>TALOS: 200 OK → registered + attested
```

---

## Quick start

### 1. Start the Registration Service (local)

```bash
cp .env.example .env
# Set ITL_ADMIN_TOKEN:  openssl rand -hex 32

docker compose up -d

# Swagger UI
open http://localhost:8080/docs
```

### 2. Build the USB agent ISO

```powershell
# Windows (PowerShell)
$date    = Get-Date -Format "yyyyMMdd"
$distDir = "dist"
New-Item -ItemType Directory -Force $distDir | Out-Null

docker build `
  --build-arg ALPINE_RELEASE=3.21.3 `
  --build-arg ITL_REG_URL=http://<your-host-ip>:8080 `
  --build-arg ITL_ROLE=worker-app `
  --output "type=local,dest=$distDir" `
  -f usb-agent/Dockerfile.usb-builder `
  usb-agent

Rename-Item "$distDir\usb-agent.iso" "itl-talos-onboarder-$date.iso"
```

```bash
# Linux / macOS
cd usb-agent && ./build-usb.sh
```

### 3. Write ISO to USB

```bash
dd if=dist/itl-talos-onboarder-$(date +%Y%m%d).iso of=/dev/sdX bs=4M status=progress
```

### 4. Boot and provision

Insert the USB in the target machine and boot from it. The wizard auto-starts and handles the full ZTP flow.

### 5. Approve the machine

```bash
# List pending machines
curl -H "Authorization: Bearer $ITL_ADMIN_TOKEN" http://localhost:8080/api/v1/machines

# Approve
curl -X POST \
  -H "Authorization: Bearer $ITL_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"role":"worker-app","hostname":"itl-worker-01"}' \
  http://localhost:8080/api/v1/machines/<machine_id>/approve
```

---

## Environment variables

| Variable | Default (local) | Description |
|----------|-----------------|-------------|
| `ITL_SERVICE_URL` | `http://localhost:8080` | Public URL of the Registration Service |
| `ITL_FACTORY_URL` | `https://factory.talos.dev` | Talos Image Factory base URL |
| `ITL_TALOS_VERSION` | `v1.9.5` | Talos Linux version to generate ISOs for |
| `ITL_ADMIN_TOKEN` | *required* | Bearer token for admin endpoints |
| `ITL_DB_URL` | SQLite | SQLAlchemy database URL |
| `ITL_CONFIG_CACHE_DIR` | `/var/lib/itl-reg/configs` | Path to cached Talos base configs |
| `ITL_ENROLLMENT_CA_DIR` | `/var/lib/itl-reg/ca` | Enrollment CA key material |
| `ITL_ENROLLMENT_CERT_DAYS` | `30` | Validity period for offline enrollment certs |

---

## Node roles

| Role | Description |
|------|-------------|
| `controlplane` | Talos control-plane node (etcd + API server) |
| `worker-infra` | Infrastructure workloads (ingress, monitoring, storage) |
| `worker-app` | Application workloads |

---

## Machine lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending_approval : POST /register
    pending_approval --> registered : POST /approve (admin)
    pending_approval --> rejected : POST /approve — reject
    pending_approval --> registered : POST /enroll (cert, offline)
    registered --> attested : config token consumed + POST /attest
    rejected --> [*]
    attested --> [*]
```

---

## Related repositories

| Repo | Description |
|------|-------------|
| [ITL.Talos.HardenedOS](https://github.com/ITlusions/ITL.Talos.HardenedOS) | Talos Linux base images + CI/CD |
| [ITL.Talos.Flavors](https://github.com/ITlusions/ITL.Talos.Flavors) | Role-specific Talos machineconfig templates |
| [ITL.Talos.NetBoot](https://github.com/ITlusions/ITL.Talos.NetBoot) | iPXE netboot server |
| [ITL.Talos.Agent](https://github.com/ITlusions/ITL.Talos.Agent) | In-cluster Talos management agent |
