# run-tests.ps1 — Run itl-provisioner tests locally or in CI (no VM needed)
# Usage:
#   .\run-tests.ps1              # run in Docker (Alpine-like, matches prod)
#   .\run-tests.ps1 -Local       # run in local venv (faster iteration)
#   .\run-tests.ps1 -Coverage    # add HTML coverage report
param(
    [switch]$Local,
    [switch]$Coverage
)

$Root   = Split-Path $PSScriptRoot -Parent | Split-Path -Parent   # repo root
$PkgDir = Join-Path $Root "src\installer-cli"

if ($Local) {
    Write-Host "[*] Running tests in local Python environment..." -ForegroundColor Cyan
    Push-Location $PkgDir
    try {
        pip install -e ".[dev]" -q
        $args = if ($Coverage) {
            @("pytest", "--cov=itl_provisioner", "--cov-report=html:htmlcov", "--cov-report=term")
        } else {
            @("pytest")
        }
        & python -m @args
        $rc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
} else {
    Write-Host "[*] Running tests in Docker (python:3.12-slim)..." -ForegroundColor Cyan
    $coverageArgs = if ($Coverage) { "--cov=itl_provisioner --cov-report=term --cov-report=html:htmlcov" } else { "" }

    $dockerCmd = @(
        "docker", "run", "--rm",
        "-v", "${PkgDir}:/app",
        "-w", "/app",
        "python:3.12-slim",
        "sh", "-c",
        "pip install -e '.[dev]' -q && python -m pytest $coverageArgs"
    )
    & $dockerCmd
    $rc = $LASTEXITCODE
}

if ($rc -eq 0) {
    Write-Host "`n[OK] All tests passed" -ForegroundColor Green
} else {
    Write-Host "`n[FAIL] Tests failed (exit $rc)" -ForegroundColor Red
}
exit $rc
