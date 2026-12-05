<#
.SYNOPSIS
    Load .env and launch the FastAPI bridge server bound to BRIDGE_HOST:BRIDGE_PORT (default 127.0.0.1:8787).
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BridgeDir = Join-Path $RepoRoot "bridge-server"
$EnvFile = Join-Path $RepoRoot ".env"

if (-not (Test-Path $EnvFile)) {
    throw "Missing $EnvFile. Run .\scripts\setup.ps1 first."
}

Get-Content -Path $EnvFile -Encoding UTF8 | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith("#")) { return }
    $idx = $line.IndexOf("=")
    if ($idx -gt 0) {
        $key = $line.Substring(0, $idx).Trim()
        $val = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
        [Environment]::SetEnvironmentVariable($key, $val, "Process")
    }
}

if (-not $env:BRIDGE_HOST) { $env:BRIDGE_HOST = "127.0.0.1" }
if (-not $env:BRIDGE_PORT) { $env:BRIDGE_PORT = "8787" }

if ($env:WATCH_TRANSPORT -eq "wp2apps_ble" -and $env:ALLOW_HARDWARE_BLE -ne "true") {
    throw "Safety interlock: WATCH_TRANSPORT=wp2apps_ble requires ALLOW_HARDWARE_BLE=true after explicit human approval."
}

Write-Host "Starting CMF Watch Bridge Server on http://$($env:BRIDGE_HOST):$($env:BRIDGE_PORT) (transport=$($env:WATCH_TRANSPORT), provider=$($env:AGENT_PROVIDER))..."
Push-Location $BridgeDir
try {
    uv run uvicorn bridge.main:app --host $env:BRIDGE_HOST --port $env:BRIDGE_PORT
} finally {
    Pop-Location
}
