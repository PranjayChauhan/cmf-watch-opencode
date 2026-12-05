<#
.SYNOPSIS
    Verify prerequisites, sync bridge-server Python environment, and initialize .env secrets.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BridgeDir = Join-Path $RepoRoot "bridge-server"
$EnvExample = Join-Path $RepoRoot ".env.example"
$EnvFile = Join-Path $RepoRoot ".env"

# Prefer rustup shims if installed so thumbv7em-none-eabi and llvm-tools are visible
$RustupBin = Join-Path $env:USERPROFILE ".cargo\bin"
if (Test-Path $RustupBin) {
    $env:PATH = "$RustupBin;$env:PATH"
}

function Assert-Command {
    param([Parameter(Mandatory = $true)][string]$Name)
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $cmd) {
        throw "Required tool '$Name' was not found on PATH. Please install it before continuing."
    }
    return $cmd.Source
}

function New-RandomSecret {
    param([int]$NumBytes = 24)
    $bytes = New-Object byte[] $NumBytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    return ([Convert]::ToBase64String($bytes) -replace '\+', '-' -replace '/', '_' -replace '=', '')
}

Write-Host "==> Checking required toolchains..."
$uvPath = Assert-Command "uv"
$cargoPath = Assert-Command "cargo"
$rustcPath = Assert-Command "rustc"

Write-Host "  uv    : $uvPath ($(uv --version))"
Write-Host "  cargo : $cargoPath ($(cargo --version))"
Write-Host "  rustc : $rustcPath ($(rustc --version))"

Write-Host "==> Verifying Python 3.12+ via uv..."
$pyVer = (uv run --python ">=3.12" python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')").Trim()
Write-Host "  Python: $pyVer"

Write-Host "==> Checking Rust embedded target (thumbv7em-none-eabi)..."
$rustupCmd = Get-Command "rustup" -ErrorAction SilentlyContinue
if ($rustupCmd) {
    $installedTargets = rustup target list --installed
    if ($installedTargets -notcontains "thumbv7em-none-eabi") {
        Write-Host "  Installing Rust target thumbv7em-none-eabi..."
        rustup target add thumbv7em-none-eabi
    } else {
        Write-Host "  Target thumbv7em-none-eabi is installed."
    }
}

Write-Host "==> Syncing bridge-server dependencies with uv..."
Push-Location $BridgeDir
try {
    uv sync --python 3.12
} finally {
    Pop-Location
}

if (-not (Test-Path $EnvFile)) {
    Write-Host "==> Creating .env from .env.example with freshly generated secrets..."
    $content = Get-Content -Path $EnvExample -Raw -Encoding UTF8
    $bridgeKey = New-RandomSecret 24
    $opencodePw = New-RandomSecret 24
    $content = $content -replace 'BRIDGE_API_KEY=change-me-run-setup-ps1', "BRIDGE_API_KEY=$bridgeKey"
    $content = $content -replace 'OPENCODE_SERVER_PASSWORD=change-me-strong-password', "OPENCODE_SERVER_PASSWORD=$opencodePw"
    Set-Content -Path $EnvFile -Value $content -Encoding UTF8 -NoNewline
    Write-Host "  Created $EnvFile (gitignored)."
} else {
    Write-Host "==> Existing .env preserved at $EnvFile."
}

Write-Host ""
Write-Host "Setup complete. Next steps:"
Write-Host "  1. Run bridge tests: Set-Location bridge-server; uv run pytest -v"
Write-Host "  2. Run watch tests : Set-Location watch-app; cargo test --target x86_64-pc-windows-msvc"
Write-Host "  3. Build .wp2app   : .\scripts\run-emulator-e2e.ps1"
