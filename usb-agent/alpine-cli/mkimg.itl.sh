#!/bin/sh
# mkimg.itl.sh — ITL Talos HardenedOS Onboarder ISO profile
# Used by: sh aports/scripts/mkimage.sh --profile itl
#
# Inherits profile_virt (minimal virt kernel), adds:
#   - python3, curl, jq, tpm2-tools baked into squashfs
#   - genapkovl-itl.sh for wizard.py + custom inittab overlay

profile_itl() {
    profile_virt
    title="ITL Talos HardenedOS Onboarder"
    kernel_flavors="virt"
    kernel_cmdline="modules=loop,squashfs,sd-mod,usb-storage quiet nomodeset alpine_dev=cdrom:iso9660 console=tty0 console=ttyS0,115200"
    apks="$apks python3 py3-click curl jq tpm2-tools openssl xorriso"
    apkovl="genapkovl-itl.sh"
}
