# create-test-vm.ps1 — Create a Hyper-V VM to test the Debian Kiosk USB ISO
# Run elevated (as Administrator)
#
# Usage:
#   .\create-test-vm.ps1
#   .\create-test-vm.ps1 -IsoPath "D:\custom\path\usb-agent.iso"
#   .\create-test-vm.ps1 -VMName "MyTest" -MemoryMB 4096
# ─────────────────────────────────────────────────────────────────────────────
param(
    [string]$VMName    = "ITL-Debian-Kiosk-Test",
    [string]$IsoPath   = "",
    [string]$VMDir     = "D:\VMs\ITLDebianKiosk",
    [int]   $MemoryMB  = 4096,
    [int]   $DiskGB    = 40,
    [int]   $vCPU      = 4,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"

# ── Elevation check ───────────────────────────────────────────────────────────
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Warning "Not running as Administrator — re-launching elevated..."
    $args = "-ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($IsoPath)  { $args += " -IsoPath `"$IsoPath`"" }
    if ($VMName)   { $args += " -VMName `"$VMName`"" }
    if ($VMDir)    { $args += " -VMDir `"$VMDir`"" }
    if ($NoStart)  { $args += " -NoStart" }
    Start-Process powershell -Verb RunAs -ArgumentList $args -Wait
    exit
}

# ── Resolve ISO path ──────────────────────────────────────────────────────────
if (-not $IsoPath) {
    $distDir = Join-Path $PSScriptRoot "..\..\dist"
    $latest  = Get-ChildItem $distDir -Filter "itl-talos-usb-agent-*.iso" -ErrorAction SilentlyContinue |
               Sort-Object Name -Descending | Select-Object -First 1
    if (-not $latest) {
        Write-Error "No USB agent ISO found in $distDir — run build-usb.sh or the PowerShell build command first."
        exit 1
    }
    $IsoPath = $latest.FullName
}

if (-not (Test-Path $IsoPath)) {
    Write-Error "ISO not found: $IsoPath"
    exit 1
}

Write-Host ""
Write-Host "═══════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  ITL Talos Onboarder — Debian Kiosk Test VM"   -ForegroundColor Cyan
Write-Host "═══════════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  VM Name : $VMName"
Write-Host "  ISO     : $IsoPath ($([math]::Round((Get-Item $IsoPath).Length/1MB,1)) MB)"
Write-Host "  Memory  : ${MemoryMB} MB"
Write-Host "  Disk    : ${DiskGB} GB"
Write-Host "  vCPUs   : $vCPU"
Write-Host ""

# ── Remove existing VM if present ────────────────────────────────────────────
if (Get-VM -Name $VMName -ErrorAction SilentlyContinue) {
    Write-Host "[!] VM '$VMName' already exists — removing..." -ForegroundColor Yellow
    Stop-VM -Name $VMName -Force -ErrorAction SilentlyContinue
    Remove-VM -Name $VMName -Force
    $vhdx = "$VMDir\$VMName.vhdx"
    if (Test-Path $vhdx) { Remove-Item -Force $vhdx }
    Write-Host "[OK] Removed"
}

New-Item -ItemType Directory -Force $VMDir | Out-Null
$vhdxPath = "$VMDir\$VMName.vhdx"

# ── Create VM ─────────────────────────────────────────────────────────────────
Write-Host "[*] Creating VM..." -ForegroundColor Green
New-VM -Name $VMName `
       -Generation 2 `
       -MemoryStartupBytes ($MemoryMB * 1MB) `
       -BootDevice VHD `
       -Path $VMDir | Out-Null

Set-VMProcessor    $VMName -Count $vCPU
Set-VMMemory       $VMName -DynamicMemoryEnabled $false

New-VHD -Path $vhdxPath -SizeBytes ($DiskGB * 1GB) -Dynamic | Out-Null
Add-VMHardDiskDrive -VMName $VMName -Path $vhdxPath

$dvd = Add-VMDvdDrive -VMName $VMName -Path $IsoPath -Passthru
Set-VMFirmware $VMName -FirstBootDevice $dvd -EnableSecureBoot Off

# Enable serial port → COM1 (named pipe — connect with PuTTY for console output)
$pipeName = "\\.\pipe\$VMName-com1"
Set-VMComPort $VMName -Number 1 -Path $pipeName

Write-Host "[OK] VM '$VMName' created" -ForegroundColor Green
Write-Host ""
Write-Host "  Serial console pipe: $pipeName"
Write-Host "  Connect with PuTTY: Serial → $pipeName, 115200 baud"
Write-Host ""

# ── Start and connect ─────────────────────────────────────────────────────────
if (-not $NoStart) {
    Write-Host "[*] Starting VM..." -ForegroundColor Green
    Start-VM -Name $VMName
    Write-Host "[OK] VM started"
    Write-Host ""
    Write-Host "[*] Opening VM console..." -ForegroundColor Green
    vmconnect localhost $VMName
}
