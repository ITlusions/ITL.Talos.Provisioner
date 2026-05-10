#!/bin/sh
# /etc/itl/start-wizard.sh
# Runs on first console at boot time.
# Starts FastAPI + Chromium kiosk pointing to http://localhost:8080
#
# Executed by /etc/rc.local (or a systemd unit baked into the live image).

set -e

LOG=/var/log/itl-wizard.log
mkdir -p /var/log /tmp/itl

echo "[$(date)] ITL Wizard starting" >> "$LOG"

# ── 1. Wait for networking ──────────────────────────────────────────────────
wait_for_network() {
    echo "[$(date)] Waiting for DHCP..." >> "$LOG"
    for iface in $(ls /sys/class/net | grep -v lo); do
        ip link set "$iface" up 2>/dev/null || true
    done
    # udhcpc may not be available on Debian — use dhclient
    if command -v dhclient >/dev/null 2>&1; then
        for iface in $(ls /sys/class/net | grep -v lo); do
            dhclient -1 -nw "$iface" 2>/dev/null || true
        done
    fi
    # Give DHCP a moment
    sleep 3
    ip -4 addr show scope global | grep -q "inet" && \
        echo "[$(date)] Network up" >> "$LOG" || \
        echo "[$(date)] No DHCP — continuing anyway" >> "$LOG"
}
wait_for_network

# ── 2. Start FastAPI backend ────────────────────────────────────────────────
cd /etc/itl
ITL_REG_URL="${ITL_REG_URL:-https://reg.itlusions.com}" \
uvicorn app:app --host 0.0.0.0 --port 8080 --log-level info \
    >> "$LOG" 2>&1 &
UVICORN_PID=$!
echo "[$(date)] uvicorn started (PID $UVICORN_PID)" >> "$LOG"

# Wait for API to respond
for i in $(seq 1 30); do
    curl -sf http://localhost:8080/ >/dev/null 2>&1 && break
    sleep 1
done
echo "[$(date)] API ready" >> "$LOG"

# ── 3. Start X11 + Chromium kiosk ──────────────────────────────────────────
export DISPLAY=:0
export XAUTHORITY=/tmp/.Xauthority

# Start Xorg on the first VT
Xorg :0 vt1 -nolisten tcp -dpms -s off \
    >> /var/log/Xorg.wizard.log 2>&1 &
sleep 2

# Disable screen blanking / DPMS
xset -display :0 s off s noblank -dpms 2>/dev/null || true

# Hide cursor
if command -v unclutter >/dev/null 2>&1; then
    unclutter -idle 0.1 -root &
fi

# Launch Chromium in kiosk mode
chromium-browser \
    --kiosk \
    --no-sandbox \
    --disable-infobars \
    --disable-translate \
    --disable-features=TranslateUI \
    --disable-pinch \
    --overscroll-history-navigation=0 \
    --no-first-run \
    --disable-restore-session-state \
    --noerrdialogs \
    --disable-session-crashed-bubble \
    --disk-cache-dir=/tmp/chromium-cache \
    --user-data-dir=/tmp/chromium-profile \
    "http://localhost:8080" \
    >> /var/log/chromium.log 2>&1 &

echo "[$(date)] Chromium kiosk launched" >> "$LOG"

# ── 4. Monitor and restart on crash ────────────────────────────────────────
trap "kill $UVICORN_PID 2>/dev/null; pkill Xorg 2>/dev/null" EXIT INT TERM

wait $UVICORN_PID
echo "[$(date)] uvicorn exited" >> "$LOG"
