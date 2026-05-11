#!/bin/bash
# build-usb.sh — Build a Debian live USB ISO with the ITL Talos Onboarder wizard
#
# Prerequisites:
#   - Docker with BuildKit support
#
# Output: dist/itl-talos-usb-agent-<date>.iso
#
# Usage:
#   ./build-usb.sh
#   ITL_REG_URL=https://myhost ./build-usb.sh
#   ITL_REG_URL=https://myhost ITL_ROLE=controlplane ./build-usb.sh
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ITL_REG_URL="${ITL_REG_URL:-https://reg.itlusions.com}"
ITL_ROLE="${ITL_ROLE:-worker-app}"
DEBIAN_RELEASE="${DEBIAN_RELEASE:-bookworm}"
DIST_DIR="${SCRIPT_DIR}/../../dist"
OUTPUT_ISO="${DIST_DIR}/itl-talos-usb-agent-$(date +%Y%m%d).iso"

mkdir -p "$DIST_DIR"

echo "══════════════════════════════════════════════════════"
echo "  ITL Talos HardenedOS — USB Onboarder Builder"
echo "  Debian release : ${DEBIAN_RELEASE}"
echo "  Default reg URL: ${ITL_REG_URL}"
echo "  Default role   : ${ITL_ROLE}"
echo "══════════════════════════════════════════════════════"
echo ""
echo "  Boot stack: GRUB → Debian live → Xorg → Chromium kiosk"
echo "  Backend   : FastAPI (uvicorn) on localhost:8080"
echo "  Wizard UI : Tailwind CSS step wizard"
echo ""
echo "  This build runs live-build inside Docker and may take"
echo "  10-20 minutes depending on network and I/O speed."
echo ""

TMP_OUT="${DIST_DIR}/__usb_out"
mkdir -p "${TMP_OUT}"

IMAGE_TAG="itl-usb-builder:$(date +%Y%m%d)"

# Step 1: Build the config image (no --privileged needed)
echo "[1/2] Building lb config image: ${IMAGE_TAG}"
docker build \
    --build-arg ITL_REG_URL="${ITL_REG_URL}" \
    --build-arg ITL_ROLE="${ITL_ROLE}" \
    --build-arg DEBIAN_RELEASE="${DEBIAN_RELEASE}" \
    --progress=plain \
    -t "${IMAGE_TAG}" \
    -f "${SCRIPT_DIR}/Dockerfile.usb-builder" \
    "${SCRIPT_DIR}"

# Step 2: Run with --privileged so lb build can call debootstrap/mknod
echo "[2/2] Running lb build (privileged)..."
docker run --privileged --rm \
    -v "${TMP_OUT}:/output" \
    "${IMAGE_TAG}"

mv "${TMP_OUT}/usb-agent.iso" "${OUTPUT_ISO}"
rm -rf "${TMP_OUT}"

ISO_SIZE=$(du -sh "${OUTPUT_ISO}" | cut -f1)
echo ""
echo "══════════════════════════════════════════════════════"
echo "  USB Onboarder ISO ready"
echo "  File : ${OUTPUT_ISO}"
echo "  Size : ${ISO_SIZE}"
echo ""
echo "  Write to USB:"
echo "    sudo dd if=${OUTPUT_ISO} of=/dev/sdX bs=4M status=progress"
echo ""
echo "  Boot sequence:"
echo "    1. GRUB menu — select node role"
echo "    2. Debian live boots, DHCP"
echo "    3. Chromium opens http://localhost:8080"
echo "    4. Wizard: detect → configure → confirm → provision → done"
echo "    5. Node reboots into Talos HardenedOS"
echo "══════════════════════════════════════════════════════"
