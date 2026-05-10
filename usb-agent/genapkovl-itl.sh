#!/bin/sh -e
# genapkovl-itl.sh — called by mkimage.sh to produce the apkovl overlay
# Usage: genapkovl-itl.sh <hostname>
# Reads: $ITL_REG_URL, $ITL_ROLE from environment (set by Dockerfile ARGs)
# Output: <hostname>.apkovl.tar.gz in the current workdir

HOSTNAME="${1:-localhost}"
tmp="$(mktemp -d)"
trap "rm -rf $tmp" EXIT

mkdir -p "$tmp/etc/itl"

# wizard.py — pre-staged by Dockerfile at /tmp/wizard.py
cp /tmp/wizard.py "$tmp/etc/itl/wizard.py"
chmod +x "$tmp/etc/itl/wizard.py"

# reg.conf — baked defaults (substituted at Docker build time via env)
cat > "$tmp/etc/itl/reg.conf" <<REGEOF
ITL_REG_URL="${ITL_REG_URL:-https://reg.itlusions.com}"
ITL_ROLE="${ITL_ROLE:-worker-app}"
REGEOF

# start-wizard.sh — python3 should be pre-baked in squashfs; fallback to network
cat > "$tmp/etc/itl/start-wizard.sh" <<'WIZEOF'
#!/bin/sh
exec </dev/tty1 >/dev/tty1 2>&1
# python3/curl/jq/tpm2-tools are declared in mkimg.itl.sh and should be in the
# squashfs. If mkimage failed to bake them (e.g. fakeroot not available at build
# time), fall back to a network apk add so provisioning still works.
if ! command -v python3 >/dev/null 2>&1; then
    echo "[ITL] python3 not in squashfs — installing via network ..."
    apk update && apk add --no-cache python3 openssl
fi
exec python3 /etc/itl/wizard.py
WIZEOF
chmod +x "$tmp/etc/itl/start-wizard.sh"

# inittab — tty1::wait blocks init until wizard exits (no getty race)
cat > "$tmp/etc/inittab" <<'TABEOF'
::sysinit:/sbin/openrc sysinit
::sysinit:/sbin/openrc boot
::wait:/sbin/openrc default
tty1::wait:/etc/itl/start-wizard.sh
tty1::respawn:/sbin/getty -L tty1 115200 vt100
tty2::respawn:/sbin/getty -L tty2 115200 vt100
ttyS0::respawn:/sbin/getty -L ttyS0 115200 vt100
::ctrlaltdel:/sbin/reboot
::shutdown:/sbin/openrc shutdown
TABEOF

tar -c -C "$tmp" . | gzip -9n > "$HOSTNAME.apkovl.tar.gz"
