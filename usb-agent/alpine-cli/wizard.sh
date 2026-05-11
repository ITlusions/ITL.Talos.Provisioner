#!/bin/sh
# ITL Talos Node Onboarder — Interactive Install Wizard
# Location  : /etc/itl/wizard.sh  (baked into Alpine USB via apkovl)
# Auto-start: /etc/local.d/00-itl-wizard.start  (OpenRC local service)
#
# Flow:
#   GRUB menu selects role via kernel args  → confirm → provision
#   No kernel args                          → interactive shell menu → confirm → provision
#   itl.mode=shell                          → drop straight to shell
#
# Kernel args consumed:
#   itl.role=<controlplane|worker-infra|worker-app>
#   itl.mode=<ztp|offline|shell>
#   itl.reg_url=<URL>
#   itl.target_disk=<device>
#   itl.auto_confirm=yes
# ─────────────────────────────────────────────────────────────────────────────
set -e

CONF="/etc/itl/reg.conf"
STATE="/tmp/itl"
mkdir -p "$STATE"
[ -f "$CONF" ] && . "$CONF"

# ── Kernel arg reader ─────────────────────────────────────────────────────────
_karg() { awk -v k="$1" 'BEGIN{n=split(k"=",a,"=");key=a[1]"="}
    {for(i=1;i<=NF;i++){if(substr($i,1,length(key))==key){print substr($i,length(key)+1);exit}}}
    ' RS=' ' /proc/cmdline 2>/dev/null; }

REG_URL="${ITL_REG_URL:-$(_karg itl.reg_url)}"
REG_URL="${REG_URL:-https://reg.itlusions.com}"
ROLE="${ITL_ROLE:-$(_karg itl.role)}"
MODE="${ITL_MODE:-$(_karg itl.mode)}"
AUTO="${ITL_AUTO_CONFIRM:-$(_karg itl.auto_confirm)}"
TARGET="${ITL_TARGET_DISK:-$(_karg itl.target_disk)}"

log()  { echo "[$(date +%H:%M:%S)] $*"; }
die()  { echo; printf '\033[1;31m[FATAL]\033[0m %s\n' "$*"; echo
         printf "Press Enter to open a debug shell..."; read -r _; exec /bin/sh; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

# ── Shell mode — exit immediately so operator gets a prompt ──────────────────
[ "$MODE" = "shell" ] && { log "Shell mode (itl.mode=shell). Run /etc/itl/wizard.sh to restart."; exit 0; }

# ── Banner ────────────────────────────────────────────────────────────────────
banner() {
    clear
    printf '\033[1;36m'
    echo "  ╔══════════════════════════════════════════════════════╗"
    echo "  ║     ITlusions — Talos HardenedOS Onboarder v1.0     ║"
    echo "  ╚══════════════════════════════════════════════════════╝"
    printf '\033[0m'
    echo ""
    _ip=$(ip -4 addr show scope global 2>/dev/null | awk '/inet /{print $2}' | head -1)
    printf "  Kernel  : %s\n"  "$(uname -r)"
    printf "  IP      : %s\n"  "${_ip:-not configured}"
    printf "  Reg URL : %s\n"  "$REG_URL"
    echo ""
}

# ── Network setup ─────────────────────────────────────────────────────────────
setup_network() {
    ip -4 addr show scope global 2>/dev/null | grep -q inet && return 0
    log "Requesting DHCP lease..."
    for iface in $(ls /sys/class/net 2>/dev/null | grep -v lo | head -4); do
        ip link set "$iface" up 2>/dev/null || true
        udhcpc -i "$iface" -t 15 -n -q 2>/dev/null \
            && log "DHCP OK on $iface" && return 0
    done
    warn "No DHCP lease — network may be unavailable"
    return 1
}

# ── Interactive role selection menu ──────────────────────────────────────────
select_role() {
    while true; do
        banner
        printf '\033[1m  Select node role:\033[0m\n\n'
        echo "   1)  Control Plane           [ZTP — network required]"
        echo "   2)  Worker — Infrastructure  [ZTP — network required]"
        echo "   3)  Worker — Application     [ZTP — network required]"
        echo "   4)  Offline Install          [USB bundle, no network]"
        echo "   5)  Drop to shell"
        echo ""
        printf "  Choice [1-5, default 3, auto in 60s]: "
        read -t 60 -r CHOICE || CHOICE="3"
        case "${CHOICE:-3}" in
            1) ROLE="controlplane"; MODE="ztp";     return 0 ;;
            2) ROLE="worker-infra"; MODE="ztp";     return 0 ;;
            3) ROLE="worker-app";   MODE="ztp";     return 0 ;;
            4) ROLE="worker-app";   MODE="offline"; return 0 ;;
            5) log "Opening shell. Run /etc/itl/wizard.sh to restart."; exec /bin/sh ;;
            *) warn "Invalid choice '$CHOICE' — try again."; sleep 1 ;;
        esac
    done
}

# ── Interactive extension selection menu ──────────────────────────────────────
# Presents a toggle menu; operator picks which extra extensions to bake in.
# EXTENSIONS is a space-separated list sent to the Registration Service as
# the "extensions" array in POST /api/v1/register.
# Default: itl-tpm-register always included; itl-security and itl-branding
# are optional toggles.
EXTENSIONS=""
select_extensions() {
    # Defaults: tpm-register always on; others start off
    _ext_tpm=1
    _ext_sec=0
    _ext_brand=0

    while true; do
        banner
        printf '\033[1m  Select extensions to bake into the ISO:\033[0m\n\n'
        printf "   1)  [%s] itl-tpm-register  (TPM attestation — always recommended)\n" \
            "$([ "$_ext_tpm"   = 1 ] && echo "X" || echo " ")"
        printf "   2)  [%s] itl-security      (kernel hardening, seccomp, audit rules)\n" \
            "$([ "$_ext_sec"   = 1 ] && echo "X" || echo " ")"
        printf "   3)  [%s] itl-branding      (ITL login banner, MOTD)\n" \
            "$([ "$_ext_brand" = 1 ] && echo "X" || echo " ")"
        echo ""
        echo "   c)  Continue with selection"
        echo ""
        printf "  Toggle [1-3] or 'c' to continue: "
        read -r EXT_CHOICE
        case "${EXT_CHOICE}" in
            1) [ "$_ext_tpm"   = 1 ] && _ext_tpm=0   || _ext_tpm=1 ;;
            2) [ "$_ext_sec"   = 1 ] && _ext_sec=0   || _ext_sec=1 ;;
            3) [ "$_ext_brand" = 1 ] && _ext_brand=0 || _ext_brand=1 ;;
            c|C|"") break ;;
            *) warn "Invalid choice — press 1, 2, 3 or c"; sleep 1 ;;
        esac
    done

    EXTENSIONS=""
    [ "$_ext_tpm"   = 1 ] && EXTENSIONS="$EXTENSIONS itl-tpm-register"
    [ "$_ext_sec"   = 1 ] && EXTENSIONS="$EXTENSIONS itl-security"
    [ "$_ext_brand" = 1 ] && EXTENSIONS="$EXTENSIONS itl-branding"
    EXTENSIONS="${EXTENSIONS# }"   # trim leading space
}

# ── Disk detection ────────────────────────────────────────────────────────────
detect_disk() {
    [ -n "$TARGET" ] && return 0
    for dev in /dev/nvme0n1 /dev/sda /dev/vda /dev/sdb; do
        [ -b "$dev" ] || continue
        TARGET="$dev"; return 0
    done
}

# ── Main ──────────────────────────────────────────────────────────────────────
setup_network || true

if [ -z "$ROLE" ]; then
    select_role
else
    banner
    log "Role pre-selected: $ROLE  (mode: ${MODE:-ztp})"
fi

MODE="${MODE:-ztp}"

# Extension selection — only for ZTP (offline installs take whatever is baked in)
EXTENSIONS="${ITL_EXTENSIONS:-}"
if [ "$MODE" = "ztp" ] && [ -z "$EXTENSIONS" ]; then
    select_extensions
fi

detect_disk

# ── Gather hardware identity ──────────────────────────────────────────────────
HW_UUID=$(cat /sys/class/dmi/id/product_uuid    2>/dev/null | tr '[:upper:]' '[:lower:]' | tr -d '\n' || echo "n/a")
HW_PROD=$(cat /sys/class/dmi/id/product_name    2>/dev/null | tr -d '\n' || echo "n/a")
HW_MAC=$(ip link show 2>/dev/null | awk '/link\/ether/{print $2;exit}' || echo "n/a")
DISK_SIZE=""
[ -b "$TARGET" ] && DISK_SIZE="$(lsblk -dno SIZE "$TARGET" 2>/dev/null || echo "?")"

# ── Confirmation screen ───────────────────────────────────────────────────────
banner
echo "  ┌─────────────────────────────────────────────────────┐"
echo "  │               Provisioning Summary                  │"
echo "  ├─────────────────────────────────────────────────────┤"
printf "  │  Role        : %-36s│\n" "$ROLE"
printf "  │  Mode        : %-36s│\n" "$MODE"
printf "  │  Target disk : %-36s│\n" "${TARGET:-NOT DETECTED}${DISK_SIZE:+ ($DISK_SIZE)}"
printf "  │  Extensions  : %-36s│\n" "${EXTENSIONS:-none}"
printf "  │  Product     : %-36s│\n" "${HW_PROD:0:36}"
printf "  │  UUID        : %-36s│\n" "${HW_UUID:0:36}"
printf "  │  MAC         : %-36s│\n" "$HW_MAC"
echo "  ├─────────────────────────────────────────────────────┤"
printf '\033[1;31m'
echo "  │  ALL DATA ON TARGET DISK WILL BE ERASED            │"
printf '\033[0m'
echo "  └─────────────────────────────────────────────────────┘"
echo ""

[ -z "$TARGET" ] && die "No target disk detected.\n  Reboot and set kernel arg: itl.target_disk=/dev/sdX"

if [ "$AUTO" != "yes" ]; then
    printf "  Type 'yes' to provision, anything else to abort: "
    read -r CONFIRM
    [ "$CONFIRM" = "yes" ] || { log "Aborted by operator."; exec /bin/sh; }
fi

# ── Install packages ──────────────────────────────────────────────────────────
log "Installing packages..."
apk add --no-cache curl jq openssl tpm2-tools 2>&1 \
    | grep -E '(Installing|ERROR|failed)' || true

# ── Determine ISO source ──────────────────────────────────────────────────────
ISO_FILE=""

if [ "$MODE" = "offline" ]; then
    log "Offline mode: scanning USB partitions for /itl/talos.iso ..."
    for dev in /dev/sd?[0-9] /dev/mmcblk?p? /dev/nvme?n?p?; do
        [ -b "$dev" ] || continue
        MNT="/mnt/usb-$(basename "$dev")"
        mkdir -p "$MNT"
        mount "$dev" "$MNT" 2>/dev/null || continue
        if [ -f "$MNT/itl/talos.iso" ]; then
            ISO_FILE="$MNT/itl/talos.iso"
            log "Found offline ISO: $ISO_FILE ($(du -sh "$ISO_FILE" | cut -f1))"
            break
        fi
        umount "$MNT" 2>/dev/null || true
    done
    [ -n "$ISO_FILE" ] || die "No offline ISO found on any USB partition at /itl/talos.iso"
else
    # ZTP: register with the Registration Service
    log "Checking Registration Service at $REG_URL ..."
    curl --silent --max-time 8 --fail "$REG_URL/healthz" >/dev/null 2>&1 \
        || die "Cannot reach $REG_URL/healthz\n  Check network or use Offline Install."

    # TPM EK fingerprint (falls back to UUID if no TPM)
    EK_FP=""
    EK_PEM="$STATE/ek.pem"
    if command -v tpm2_flushcontext >/dev/null 2>&1; then
        tpm2_flushcontext --transient-object 2>/dev/null || true
        tpm2_getekcertificate --ek-certificate "$EK_PEM" --nv-index 0x01c00002 2>/dev/null \
        && EK_FP=$(openssl dgst -sha256 -hex "$EK_PEM" | awk '{print $2}')
    fi
    if [ -z "$EK_FP" ]; then
        EK_FP="no-tpm-$(echo "$HW_UUID" | tr -d '-' | cut -c1-16)"
        warn "No TPM EK cert — using UUID fingerprint: $EK_FP"
    fi
    log "EK fingerprint: $EK_FP"

    log "Registering with $REG_URL ..."
    # Build extensions JSON array from space-separated EXTENSIONS variable
    EXT_JSON="[]"
    if [ -n "$EXTENSIONS" ]; then
        EXT_JSON="["
        _first=1
        for _e in $EXTENSIONS; do
            [ "$_first" = "1" ] && EXT_JSON="${EXT_JSON}\"${_e}\"" || EXT_JSON="${EXT_JSON},\"${_e}\""
            _first=0
        done
        EXT_JSON="${EXT_JSON}]"
    fi
    PAYLOAD=$(printf '{"ek_fingerprint":"%s","hw_uuid":"%s","hw_mac":"%s","hw_product":"%s","desired_role":"%s","extensions":%s}' \
        "$EK_FP" "$HW_UUID" "$HW_MAC" "$HW_PROD" "$ROLE" "$EXT_JSON")
    RESPONSE=$(curl --silent --fail --max-time 30 --retry 3 --retry-delay 5 \
        -X POST -H "Content-Type: application/json" -d "$PAYLOAD" \
        "$REG_URL/api/v1/register") \
        || die "Registration POST failed."

    ISO_URL=$(printf '%s' "$RESPONSE" | jq -r '.iso_url // empty' 2>/dev/null)
    [ -n "$ISO_URL" ] || die "Registration response missing iso_url.\nResponse: $RESPONSE"
    log "Assigned role : $(printf '%s' "$RESPONSE" | jq -r '.role // "?"')"
    log "Config URL    : $(printf '%s' "$RESPONSE" | jq -r '.config_url // "?"')"

    ISO_FILE="$STATE/talos.iso"
    log "Downloading Talos ISO from: $ISO_URL"
    curl --location --progress-bar --output "$ISO_FILE" --retry 3 "$ISO_URL" \
        || die "ISO download failed from $ISO_URL"
    log "ISO downloaded: $(du -sh "$ISO_FILE" | cut -f1)"
fi

# ── Write ISO to disk ─────────────────────────────────────────────────────────
log "Writing to $TARGET ..."
umount "${TARGET}"?* 2>/dev/null || true
dd if="$ISO_FILE" of="$TARGET" bs=4M status=progress oflag=sync \
    || die "dd failed writing to $TARGET"
sync

log "Provisioning complete."
echo ""
echo "  Remove the USB drive, then the machine will reboot into Talos."
echo "  Talos will fetch its machineconfig from: $REG_URL"
echo ""
sleep 5
reboot
