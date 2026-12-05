<#
.SYNOPSIS
    Load .env and launch OpenCode headless server bound strictly to 127.0.0.1:4096 with HTTP Basic Auth.
#>
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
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

if (-not (Get-Command "opencode" -ErrorAction SilentlyContinue)) {
    throw "opencode CLI not found on PATH. Install OpenCode before running this script."
}

if (-not $env:OPENCODE_SERVER_PASSWORD -or $env:OPENCODE_SERVER_PASSWORD -eq "change-me-strong-password") {
    throw "OPENCODE_SERVER_PASSWORD must be set to a strong secret in .env (run .\scripts\setup.ps1)."
}

if (-not $env:OPENCODE_SERVER_USERNAME) {
    $env:OPENCODE_SERVER_USERNAME = "opencode"
}

$port = 4096
if ($env:OPENCODE_BASE_URL -match ':(\d+)(/|$)') {
    $port = [int]$Matches[1]
}

Write-Host "Starting OpenCode headless server on http://127.0.0.1:$port (Basic Auth enabled)..."
opencode serve --hostname 127.0.0.1 --port $port
