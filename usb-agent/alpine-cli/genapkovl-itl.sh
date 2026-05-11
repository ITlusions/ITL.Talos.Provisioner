#!/bin/sh -e
# genapkovl-itl.sh — called by mkimage.sh to produce the apkovl overlay
# Usage: genapkovl-itl.sh <hostname>
# Reads: $ITL_REG_URL, $ITL_ROLE from environment (set by Dockerfile ARGs)
# Output: <hostname>.apkovl.tar.gz in the current workdir

HOSTNAME="${1:-localhost}"
tmp="$(mktemp -d)"
trap "rm -rf $tmp" EXIT

mkdir -p "$tmp/etc/itl/lib"
mkdir -p "$tmp/usr/local/bin"

# wizard.py — kept as fallback (stdlib-only, no deps)
cp /tmp/wizard.py "$tmp/etc/itl/wizard.py"
chmod +x "$tmp/etc/itl/wizard.py"

# itl_provisioner Python package — copy pure-Python source (no compilation needed)
# py3-click is baked into the squashfs via mkimg.itl.sh apks.
if [ -d /tmp/itl-src/itl_provisioner ]; then
    cp -r /tmp/itl-src/itl_provisioner "$tmp/etc/itl/lib/itl_provisioner"
fi

# /usr/local/bin/itl-provision — thin wrapper that exposes PYTHONPATH
cat > "$tmp/usr/local/bin/itl-provision" <<'WRAPPER'
#!/bin/sh
export PYTHONPATH=/etc/itl/lib
exec python3 -m itl_provisioner.cli "$@"
WRAPPER
chmod +x "$tmp/usr/local/bin/itl-provision"

# reg.conf — baked defaults (substituted at Docker build time via env)
cat > "$tmp/etc/itl/reg.conf" <<REGEOF
ITL_REG_URL="${ITL_REG_URL:-https://reg.itlusions.com}"
ITL_ROLE="${ITL_ROLE:-worker-app}"
REGEOF

# start-wizard.sh — prefers itl-provision CLI; falls back to wizard.py
# Works on any console (tty1, ttyS0, etc.) — does NOT hardcode /dev/tty1
cat > "$tmp/etc/itl/start-wizard.sh" <<'WIZEOF'
#!/bin/sh
TTY=$(tty 2>/dev/null || echo /dev/tty1)
exec <"$TTY" >"$TTY" 2>&1
# Ensure python3 is available (baked into squashfs; apk add as last resort)
if ! command -v python3 >/dev/null 2>&1; then
    echo "[ITL] python3 not in squashfs — installing via network ..."
    apk update && apk add --no-cache python3 py3-click openssl
fi
# Use the full CLI if the package was embedded; fall back to wizard.py
if [ -d /etc/itl/lib/itl_provisioner ] && command -v python3 >/dev/null 2>&1; then
    exec /usr/local/bin/itl-provision run
fi
exec python3 /etc/itl/wizard.py
WIZEOF
chmod +x "$tmp/etc/itl/start-wizard.sh"

# /root/.profile — auto-launch wizard after auto-login on any console
mkdir -p "$tmp/root"
cat > "$tmp/root/.profile" <<'PROFEOF'
#!/bin/sh
# Auto-launch ITL wizard on login (works on tty1, ttyS0, ssh)
[ -x /etc/itl/start-wizard.sh ] && exec /etc/itl/start-wizard.sh
PROFEOF

# inittab
#  - tty1: run wizard directly (wait), then respawn getty as shell
#  - ttyS0: auto-login as root (-a root), profile runs wizard automatically
cat > "$tmp/etc/inittab" <<'TABEOF'
::sysinit:/sbin/openrc sysinit
::sysinit:/sbin/openrc boot
::wait:/sbin/openrc default
tty1::wait:/etc/itl/start-wizard.sh
tty1::respawn:/sbin/getty -L tty1 115200 vt100
tty2::respawn:/sbin/getty -L tty2 115200 vt100
ttyS0::respawn:/sbin/getty -L -a root ttyS0 115200 vt100
::ctrlaltdel:/sbin/reboot
::shutdown:/sbin/openrc shutdown
TABEOF

tar -c -C "$tmp" . | gzip -9n > "$HOSTNAME.apkovl.tar.gz"
