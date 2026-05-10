# Architecture

## Overview

ITL.Talos.Onboarder is a zero-touch provisioning (ZTP) platform for Talos Linux nodes. It consists of two components:

| Component | Technology | Purpose |
|-----------|-----------|---------|
| USB Agent | Alpine Linux ISO | Runs on bare-metal at first boot, identifies the machine, drives the provisioning flow |
| Registration Service | FastAPI + SQLite | Central backend — records machines, issues tokens, delivers Talos configs |

```mermaid
flowchart TD
    USB["USB Agent ISO\n(Alpine Linux)"] -->|"boot"| WIZ["wizard.py\nauto-starts"]
    WIZ -->|"POST /api/v1/register\nTPM EK + SMBIOS"| REG

    subgraph REG["Registration Service — FastAPI + SQLite"]
        direction TB
        R1["/api/v1/register — USB agent"]
        R2["/api/v1/config/TOKEN — Talos boot"]
        R3["/api/v1/attest — Talos first boot"]
        R4["/api/v1/machines* — Admin"]
    end

    WIZ -->|"downloads role ISO, dd to disk, reboot"| TALOS
    TALOS["Talos node"] -->|"GET /api/v1/config/TOKEN"| REG
    TALOS -->|"POST /api/v1/attest"| REG
    TALOS -->|"joins cluster"| K8S["Kubernetes cluster"]
```

---

## USB Agent

The USB agent is an Alpine Linux live ISO built with the Alpine `mkimage` toolchain. The build produces a self-contained ISO — all packages are baked into the squashfs, no network package install at boot.

### Boot sequence

```mermaid
flowchart LR
    FW["UEFI / BIOS"] --> GRUB["GRUB menu\n(role selection)"]
    GRUB --> ALPINE["Alpine boots"]
    ALPINE --> TTY["tty1::respawn\nstart-wizard.sh"]
    TTY --> WIZ["python3 /etc/itl/wizard.py"]
    WIZ --> FLOW{"mode?"}
    FLOW -->|"ztp"| ZTP["ZTP flow"]
    FLOW -->|"offline"| OFF["Offline flow"]
    FLOW -->|"shell"| SH["Alpine shell"]
    ZTP --> DD["dd Talos ISO → disk"]
    OFF --> DD
    DD --> RBT["reboot"]
```

### Kernel args

| Arg | Values | Default | Description |
|-----|--------|---------|-------------|
| `itl.reg_url` | URL | baked at build | Registration Service URL |
| `itl.role` | `controlplane` / `worker-infra` / `worker-app` | baked at build | Node role |
| `itl.mode` | `ztp` / `offline` / `shell` | `ztp` | Provisioning mode |
| `itl.target_disk` | e.g. `/dev/sda` | auto-detect | Target disk for Talos ISO |
| `itl.auto_confirm` | `yes` | interactive | Skip confirmation prompt |

### Build args (Dockerfile.usb-builder)

| Arg | Default | Description |
|-----|---------|-------------|
| `ALPINE_RELEASE` | `3.21.3` | Alpine point release |
| `ITL_REG_URL` | `https://reg.itlusions.com` | Baked-in Registration Service URL |
| `ITL_ROLE` | `worker-app` | Baked-in default node role |

---

## Registration Service

FastAPI application backed by SQLite (local) or any SQLAlchemy-compatible database (production).

### Modules

| File | Responsibility |
|------|---------------|
| `main.py` | FastAPI app, all route handlers |
| `models.py` | SQLModel ORM (`Machine` table) + Pydantic request/response schemas |
| `config_generator.py` | Generates machine-specific Talos `MachineConfig` YAML from role base config |
| `enrollment_ca.py` | Enrollment PKI — issues short-lived certs for offline self-enrollment |
| `tpm_verifier.py` | TPM EK certificate structural verification |

### Machine state machine

```mermaid
stateDiagram-v2
    [*] --> pending_approval : POST /register
    pending_approval --> registered : POST /approve (admin)
    pending_approval --> rejected : POST /approve — reject
    pending_approval --> registered : POST /enroll (cert, offline)
    registered --> attested : GET /config/TOKEN consumed + POST /attest
    rejected --> [*]
    attested --> [*]
```

### Token flow

```mermaid
sequenceDiagram
    participant USB as USB Agent
    participant REG as Registration Service
    participant TALOS as Talos node

    USB->>REG: POST /api/v1/register (EK fingerprint + SMBIOS)
    REG-->>USB: machine_id, config_url (one-time token)
    USB->>USB: write talos.config=TOKEN to kernel args
    USB->>USB: dd Talos ISO → disk, reboot
    TALOS->>REG: GET /api/v1/config/TOKEN
    REG-->>TALOS: MachineConfig YAML (token consumed → 410 on retry)
    TALOS->>TALOS: apply config, join cluster
    TALOS->>REG: POST /api/v1/attest
    REG-->>TALOS: 200 OK (machine → attested)
```

---

## Security model

### Online ZTP

- Registration endpoint is public — any machine can present an EK fingerprint
- Machines require **admin approval** before a config token is issued
- Admin token (`ITL_ADMIN_TOKEN`) is required for all `/api/v1/machines*` endpoints
- Config tokens are single-use and stored hashed

### Offline / airgapped

- Admin generates an enrollment cert (signed by Enrollment CA, valid 30 days)
- Cert + private key are embedded in the Talos `MachineConfig` at `/var/lib/itl-tpm/`
- On first boot, `tpm-attest.sh` signs a random nonce with the private key
- Registration Service verifies cert chain (Enrollment CA) + nonce signature
- After successful enrollment the private key is deleted by the Talos extension
- No admin token or prior manual import required

### Enrollment key protection (ZTP online flow)

When the USB agent calls `POST /request-cert` during online ZTP, the enrollment private key is protected by two independent layers:

| Layer | Mechanism | Where | What it prevents |
|-------|-----------|-------|-----------------|
| **Layer 1** — Transport | RSA-OAEP-SHA256, TPM wrapping key | In-flight | Key exfiltration from server response, even with TLS termination |
| **Layer 2** — At-rest | AES-256-CBC-PBKDF2 + TPM Storage-hierarchy seal | EFI partition | Key extraction from the EFI FAT32 partition on any other machine |

```
USB Agent (Alpine)                    Registration Service
──────────────────                    ────────────────────
tpm2_createprimary
tpm2_create (RSA-2048 OAEP decrypt)
tpm2_readpublic → wrapping_key_pem
                                      POST /request-cert {wrapping_key_pem}
                                      ← encrypt enrollment_key with wrapping_key
                                      enrollment_key_encrypted_b64 in response
tpm2_rsadecrypt → plaintext key (in memory only)
openssl rand 32 → AES key
openssl enc (AES-256-CBC) → enrollment.key.enc
tpm2_create (seal AES key)
rm AES key from disk
── write to EFI /itl/ ──────────────────────────────────
  enrollment.crt         (X.509 cert)
  enrollment.key.enc     (AES-256-CBC ciphertext)
  enrollment.seal.pub    (TPM seal object public area)
  enrollment.seal.priv   (TPM seal object private area)
  enrollment-ca.crt      (Enrollment CA)
```

On Talos first boot, `tpm-attest.sh` unseals the AES key from the TPM, decrypts the enrollment key into `/run` (tmpfs), uses it for the `POST /enroll` challenge-response, then immediately deletes it.

The plaintext enrollment key never touches disk. The sealed key can only be decrypted by the specific TPM chip that created the seal object.

### Enrollment certificate extensions

Issued enrollment certificates carry the following extensions beyond the standard clientAuth EKU:

| Extension | Value | Purpose |
|-----------|-------|---------|
| `keyEncipherment` | True | Signals the cert can be used to encrypt/wrap key material |
| `subjectKeyIdentifier` | From public key | Unique cert identifier for OCSP/CRL future use |
| `authorityKeyIdentifier` | From CA public key | Chain verification |
| URI SAN | `urn:itl:ek:<ek_fingerprint>` | Binds cert to the specific TPM EK — verified by `tpm-cert-check.sh` before use |

---

## Production deployment

See [kubernetes.md](kubernetes.md) for Kubernetes + Traefik ingress deployment.

The Registration Service is a stateless FastAPI app — it can be scaled horizontally when using a shared database (PostgreSQL recommended for production over SQLite).
