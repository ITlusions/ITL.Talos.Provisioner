# qemu-test.ps1 -- Boot the Alpine CLI ISO in QEMU (via Docker) and capture serial output
# Usage:
#   .\qemu-test.ps1                      # boot, wait 60s, dump serial log
#   .\qemu-test.ps1 -Timeout 120         # longer wait
#   .\qemu-test.ps1 -Interactive         # attach to serial console (Ctrl-C to exit)
#   .\qemu-test.ps1 -Command "itl-provision detect --json"  # run a command and exit
param(
    [string]$IsoPath    = "",
    [int]   $Timeout    = 90,
    [switch]$Interactive,
    [string]$Command    = ""
)

$ErrorActionPreference = "Stop"

# Resolve ISO
if (-not $IsoPath) {
    $distDir = Join-Path $PSScriptRoot "..\..\dist"
    $f = Get-ChildItem $distDir -Filter "usb-agent-cli.iso" -ErrorAction SilentlyContinue |
         Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $f) { Write-Error "usb-agent-cli.iso not found in $distDir"; exit 1 }
    $IsoPath = $f.FullName
}
if (-not (Test-Path $IsoPath)) { Write-Error "ISO not found: $IsoPath"; exit 1 }

$sizeMB = [math]::Round((Get-Item $IsoPath).Length / 1MB, 1)
$logFile = Join-Path ([System.IO.Path]::GetTempPath()) "itl-qemu-serial.log"

Write-Host ""
Write-Host "=== ITL QEMU Boot Test ===" -ForegroundColor Cyan
Write-Host "  ISO     : $IsoPath ($sizeMB MB)"
Write-Host "  Timeout : ${Timeout}s"
Write-Host "  Log     : $logFile"
Write-Host ""

# Build the QEMU command
# -nographic + -serial stdio: all output to stdout, no SDL window needed
# -m 512: 512 MB RAM (enough for Alpine live)
# -smp 1: single core (faster boot in CI)
# -cdrom: boot the ISO
# -boot d: boot from CD
# -no-reboot: stop when VM would reboot (end of wizard)
$qemuArgs = @(
    "qemu-system-x86_64",
    "-m", "512",
    "-smp", "1",
    "-no-reboot",
    "-display", "none",
    "-serial", "stdio",
    "-cdrom", "/iso/usb-agent-cli.iso",
    "-boot", "d"
)

# In CI / non-interactive: capture serial output, check for expected strings
if ($Interactive) {
    Write-Host "[*] Starting interactive QEMU session (Ctrl-A X to exit)..." -ForegroundColor Green
    docker run --rm -it `
        -v "${IsoPath}:/iso/usb-agent-cli.iso:ro" `
        alpine:3.21 `
        sh -c "apk add --no-cache qemu-system-x86_64 2>/dev/null; $($qemuArgs -join ' ')"
    exit $LASTEXITCODE
}

Write-Host "[*] Booting in Docker QEMU (headless, ${Timeout}s timeout)..." -ForegroundColor Green

# Run QEMU in background, tee output to log file
$job = Start-Job -ScriptBlock {
    param($iso, $args, $log)
    docker run --rm `
        -v "${iso}:/iso/usb-agent-cli.iso:ro" `
        alpine:3.21 `
        sh -c "apk add --no-cache qemu-system-x86_64 2>/dev/null; $($args -join ' ')" 2>&1 |
        Tee-Object -FilePath $log
} -ArgumentList $IsoPath, $qemuArgs, $logFile

# Poll for expected boot strings
$deadline = [DateTime]::Now.AddSeconds($Timeout)
$found    = @{}
$expected = @{
    "kernel_ok"   = "Uncompressing Linux|Welcome to Alpine"
    "login"       = "login:|localhost:~#"
    "cli_started" = "ITlusions|itl-provision|Hardware Detection"
}

Write-Host "  Watching for boot milestones..." -ForegroundColor Gray

while ([DateTime]::Now -lt $deadline) {
    Start-Sleep -Milliseconds 500
    if (Test-Path $logFile) {
        $log = Get-Content $logFile -Raw -ErrorAction SilentlyContinue
        foreach ($key in $expected.Keys) {
            if (-not $found[$key] -and $log -match $expected[$key]) {
                $found[$key] = $true
                $elapsed = [math]::Round(($deadline - [DateTime]::Now).TotalSeconds)
                Write-Host "  [+] $key  (${elapsed}s remaining)" -ForegroundColor Green
            }
        }
    }
    # Stop early if we've seen CLI start or login prompt
    if ($found["cli_started"] -or $found["login"]) { break }
    # Stop if job finished
    if ($job.State -eq "Completed") { break }
}

# Stop the QEMU container
Stop-Job $job -ErrorAction SilentlyContinue
Remove-Job $job -Force -ErrorAction SilentlyContinue
docker ps -q --filter "ancestor=alpine:3.21" | ForEach-Object { docker stop $_ 2>$null }

Write-Host ""
Write-Host "=== Boot results ===" -ForegroundColor Cyan
foreach ($key in $expected.Keys) {
    $status = if ($found[$key]) { "[PASS]" } else { "[MISS]" }
    $color  = if ($found[$key]) { "Green" } else { "Yellow" }
    Write-Host "  $status $key" -ForegroundColor $color
}

# Show last 30 lines of serial log
Write-Host ""
Write-Host "--- Serial output (last 30 lines) ---" -ForegroundColor Gray
Get-Content $logFile -Tail 30 -ErrorAction SilentlyContinue

$passed = ($found.Values | Where-Object { $_ }).Count
$total  = $expected.Count
Write-Host ""
if ($passed -ge 1) {
    Write-Host "[OK] Boot test: $passed/$total milestones reached" -ForegroundColor Green
    exit 0
} else {
    Write-Host "[FAIL] No boot milestones reached — check serial log above" -ForegroundColor Red
    exit 1
}
