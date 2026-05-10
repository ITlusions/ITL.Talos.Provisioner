# Registration Service API

FastAPI service that handles machine registration, TPM attestation, one-time MachineConfig delivery, and offline cert-based enrollment.

- Local: `http://localhost:8080`
- Docs (Swagger UI): `http://localhost:8080/docs`
- Production: `https://reg.itlusions.com` (behind Traefik ingress)

---

## Endpoints

### Public (no auth)

#### `POST /api/v1/register`

Called by the USB agent on first boot. Registers a new machine by TPM EK fingerprint.

**Request**
```json
{
  "ek_fingerprint": "<64-char SHA-256 hex>",
  "ek_cert_pem":    "<base64-encoded PEM>",
  "ek_source":      "cert",
  "hw_uuid":        "...",
  "hw_mac":         "...",
  "hw_serial":      "...",
  "hw_product":     "...",
  "desired_role":   "worker-app"
}
```

**Response**
```json
{
  "machine_id":  "<uuid>",
  "status":      "pending_approval",
  "iso_url":     "https://github.com/.../itl-talos-worker-app-amd64.iso",
  "config_url":  "https://reg.itlusions.com/api/v1/config/<token>"
}
```

---

#### `POST /api/v1/attest`

Called by the Talos `itl-tpm-register` extension on first boot to confirm the node is running Talos with the expected TPM identity.

**Request**
```json
{
  "machine_id":    "<uuid>",
  "ek_fingerprint": "<64-char hex>"
}
```

**Response** — the `action` field instructs the extension what to do:

| `status` | `action` | Extension behaviour |
|----------|----------|---------------------|
| `attested` / `already_attested` | `none` | Write attested flag, normal boot |
| `pending_approval` | `none` | Write pending file, continue boot |
| `revoked` | `none` | Write revoked file, log warning, continue boot |
| `revoked` | `wipe` | Trigger `talosctl reset --graceful=false`, reboot into maintenance |

---

#### `GET /api/v1/config/{token}`

One-time MachineConfig endpoint. Returns the machine-specific Talos `MachineConfig` YAML. The token is consumed on first fetch — subsequent requests return `410 Gone`.

**Response**: `text/yaml` — full Talos `MachineConfig`

---

#### `GET /healthz`

Liveness probe. Returns `200 OK` with body `ok`.

---

### Cert-based (offline enrollment)

#### `POST /api/v1/machines/enroll`

Called by offline-provisioned Talos nodes. No admin token required — authenticated by the Enrollment CA certificate via challenge-response.

**Request**
```json
{
  "machine_id":    "<uuid>",
  "cert_pem":      "<enrollment cert PEM>",
  "nonce":         "<random hex>",
  "nonce_sig_b64": "<base64 RSA signature of nonce>"
}
```

The Enrollment CA verifies the cert chain and the nonce signature. On success the machine is registered and immediately attested.

---

### Admin (Bearer token)

All endpoints below require:
```
Authorization: Bearer <ITL_ADMIN_TOKEN>
```

#### `GET /api/v1/machines`

List all machines with status, role, EK fingerprint, and timestamps.

#### `POST /api/v1/machines/{machine_id}/approve`

Approve a pending machine and assign role + hostname.

**Request**
```json
{
  "role":        "worker-app",
  "hostname":    "itl-worker-01",
  "assigned_ip": "10.0.1.10"
}
```

#### `POST /api/v1/machines/{machine_id}/revoke`

Revoke a machine. Blocks it from re-attesting and optionally schedules a remote wipe.

**Request**
```json
{
  "wipe":   true,
  "reason": "decommission — rack 3 removed"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `wipe` | bool | When `true`, the next `POST /attest` from this machine returns `action=wipe`. The Talos extension triggers `talosctl reset --graceful=false`, wiping STATE + EPHEMERAL and rebooting into maintenance mode. |
| `reason` | string | Optional audit note — written to the service log. |

When `wipe=false` the machine is blocked from re-attesting but not actively destroyed. Use this when you want to decommission cleanly or investigate first.

A revoked machine cannot re-register, request certs, or receive configs. To re-activate, call `POST /approve`.

#### `GET /api/v1/machines/{machine_id}/offline-bundle`

Generate a pre-provisioned offline bundle payload for airgapped installs. Returns:
- ISO download URL
- One-time config token
- Enrollment certificate + private key (embedded into MachineConfig by `build-usb-offline.sh`)

#### `POST /api/v1/machines/import`

Import a machine from an offline TPM receipt. The receipt is written to the EFI partition by the USB agent during offline install and contains the EK fingerprint + hardware identity.

---

### Machine-authenticated (no admin token)

#### `POST /api/v1/machines/{machine_id}/request-cert`

Issue an enrollment certificate for the machine. **No admin token required.** Authentication is via the machine's TPM EK material — the same EK cert that was presented during `POST /register` must be re-presented here, and the service re-verifies its signature before issuing the cert.

This endpoint is called automatically by `tpm-register.sh` after a successful registration. Engineers do not need to call it manually.

**Request**
```json
{
  "ek_fingerprint":   "<64-char hex SHA-256>",
  "ek_cert_pem":      "<base64-encoded EK cert PEM>",
  "ek_source":        "cert",
  "wrapping_key_pem": "<RSA-2048 public key PEM — optional>"
}
```

`wrapping_key_pem` is a TPM-resident RSA-2048 OAEP-SHA256 decrypt key generated by `generate_wrapping_key()` in the USB agent. When present, the server encrypts the enrollment private key with this public key (Layer 1 transport protection). When absent, the key is returned in plaintext (TLS is the only protection).

**Response**

The `enrollment_key_pem` and `enrollment_key_encrypted_b64` fields are mutually exclusive — exactly one will be non-empty:

```json
{
  "machine_id":              "<uuid>",
  "role":                    "worker-app",
  "enrollment_cert_pem":     "-----BEGIN CERTIFICATE-----\n...",
  "enrollment_key_pem":      "-----BEGIN RSA PRIVATE KEY-----\n...",
  "enrollment_key_encrypted_b64": "",
  "enrollment_ca_pem":       "-----BEGIN CERTIFICATE-----\n...",
  "valid_days":              30,
  "message":                 "Enrollment cert issued — save key securely"
}
```

When `wrapping_key_pem` was provided and encryption succeeded:

```json
{
  "machine_id":              "<uuid>",
  "role":                    "worker-app",
  "enrollment_cert_pem":     "-----BEGIN CERTIFICATE-----\n...",
  "enrollment_key_pem":      "",
  "enrollment_key_encrypted_b64": "<base64 RSA-OAEP-SHA256 ciphertext>",
  "enrollment_ca_pem":       "-----BEGIN CERTIFICATE-----\n...",
  "valid_days":              30,
  "message":                 "Enrollment cert issued — save key securely"
}
```

The issued cert carries:
- `keyEncipherment` key usage
- `SubjectKeyIdentifier` and `AuthorityKeyIdentifier` extensions
- URI SAN: `urn:itl:ek:<ek_fingerprint>` — binds the cert to this specific TPM

The URI SAN is verified by `tpm-cert-check.sh` on the Talos node before the cert is presented to the Registration Service for enrollment.



## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `ITL_ADMIN_TOKEN` | *required* | Bearer token for admin endpoints |
| `ITL_SERVICE_URL` | `http://localhost:8080` | Public URL returned in `config_url` responses |
| `ITL_FACTORY_URL` | `https://factory.talos.dev` | Talos Image Factory base URL |
| `ITL_TALOS_VERSION` | `v1.9.5` | Talos Linux version to generate ISOs for |
| `ITL_DB_URL` | `sqlite:////var/lib/itl-reg/db/machines.db` | SQLAlchemy database URL |
| `ITL_CONFIG_CACHE_DIR` | `/var/lib/itl-reg/configs` | Directory of pre-downloaded Talos base configs |
| `ITL_ENROLLMENT_CA_DIR` | `/var/lib/itl-reg/ca` | Enrollment CA key material (auto-generated on first start) |
| `ITL_ENROLLMENT_CERT_DAYS` | `30` | Validity period for offline enrollment certs |

---

## Local development

```bash
cp .env.example .env
# Set ITL_ADMIN_TOKEN

docker compose up -d

# Swagger UI
open http://localhost:8080/docs

# Health check
curl http://localhost:8080/healthz

# List machines (admin)
curl -H "Authorization: Bearer $ITL_ADMIN_TOKEN" http://localhost:8080/api/v1/machines
```
