# create-test-vm.ps1 -- Create a Hyper-V VM to test the Alpine CLI USB ISO
param(
    [string]$VMName   = "ITL-Alpine-CLI-Test",
    [string]$IsoPath  = "",
    [string]$VMDir    = "D:\VMs\ITLAlpineCLI",
    [int]   $MemoryMB = 2048,
    [int]   $DiskGB   = 40,
    [int]   $vCPU     = 2,
    [switch]$NoStart
)
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $a = "-ExecutionPolicy Bypass -File `"$PSCommandPath`""
    if ($IsoPath) { $a += " -IsoPath `"$IsoPath`"" }
    if ($VMDir)   { $a += " -VMDir `"$VMDir`"" }
    if ($NoStart) { $a += " -NoStart" }
    Start-Process powershell -Verb RunAs -ArgumentList $a -Wait; exit
}
if (-not $IsoPath) {
    $distDir = Join-Path $PSScriptRoot "..\..\dist"
    $f = Get-ChildItem $distDir -Filter "usb-agent-cli.iso" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $f) { Write-Error "usb-agent-cli.iso not found in $distDir"; exit 1 }
    $IsoPath = $f.FullName
}
if (-not (Test-Path $IsoPath)) { Write-Error "ISO not found: $IsoPath"; exit 1 }
$sizeMB = [math]::Round((Get-Item $IsoPath).Length/1MB,1)
Write-Host ""
Write-Host "=== ITL Alpine CLI Test VM ===" -ForegroundColor Cyan
Write-Host "  VM    : $VMName"
Write-Host "  ISO   : $IsoPath ($sizeMB MB)"
Write-Host "  RAM   : $MemoryMB MB    Disk: $DiskGB GB    vCPU: $vCPU"
Write-Host ""
if (Get-VM -Name $VMName -ErrorAction SilentlyContinue) {
    Write-Host "[!] Removing existing VM '$VMName'..." -ForegroundColor Yellow
    Stop-VM -Name $VMName -TurnOff -Force -ErrorAction SilentlyContinue
    Remove-VM -Name $VMName -Force
    $old = $VMDir + "\" + $VMName + ".vhdx"
    if (Test-Path $old) { Remove-Item -Force $old }
}
New-Item -ItemType Directory -Force $VMDir | Out-Null
$vhdxPath = $VMDir + "\" + $VMName + ".vhdx"
Write-Host "[*] Creating Gen1 VM..." -ForegroundColor Green
New-VM -Name $VMName -Generation 1 -MemoryStartupBytes ($MemoryMB*1MB) -BootDevice CD -Path $VMDir | Out-Null
Set-VMProcessor $VMName -Count $vCPU
Set-VMMemory $VMName -DynamicMemoryEnabled $false
New-VHD -Path $vhdxPath -SizeBytes ($DiskGB*1GB) -Dynamic | Out-Null
Add-VMHardDiskDrive -VMName $VMName -Path $vhdxPath
Set-VMDvdDrive -VMName $VMName -Path $IsoPath
Set-VMBios $VMName -StartupOrder @("CD","IDE","LegacyNetworkAdapter","Floppy")
$pipeName = "\\.\pipe\" + $VMName + "-com1"
Set-VMComPort $VMName -Number 1 -Path $pipeName
# Prefer External (full LAN) → "Default Switch" (Hyper-V NAT, always present) → isolated
$sw = Get-VMSwitch | Where-Object SwitchType -eq External | Select-Object -First 1
if (-not $sw) { $sw = Get-VMSwitch | Where-Object Name -eq "Default Switch" | Select-Object -First 1 }
if ($sw) { Get-VMNetworkAdapter $VMName | Connect-VMNetworkAdapter -SwitchName $sw.Name; Write-Host "  Switch: $($sw.Name) ($($sw.SwitchType))" }
else     { Write-Host "  No switch found -- VM isolated (no DHCP)" -ForegroundColor Yellow }
Write-Host "[OK] VM created" -ForegroundColor Green
Write-Host "  VHDX : $vhdxPath"
Write-Host "  COM1 : $pipeName (PuTTY 115200)"
Write-Host ""
if (-not $NoStart) {
    Write-Host "[*] Starting VM and opening console..." -ForegroundColor Green
    Start-VM -Name $VMName
    vmconnect localhost $VMName
}