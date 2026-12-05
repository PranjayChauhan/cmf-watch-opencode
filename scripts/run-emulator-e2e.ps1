<#
.SYNOPSIS
    Build agent-control.wp2app and verify/run the emulator-only (netsimd --hci-port) E2E sequence.
    NEVER touches physical hardware (--address is strictly forbidden here).
#>
param(
    [int]$Version = 1,
    [int]$HciPort = 6400,
    [switch]$LaunchNetsim
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$WorkspaceRoot = Split-Path -Parent $RepoRoot
$SdkDir = Join-Path $WorkspaceRoot "cmf-watch-sdk"
$UtilsDir = Join-Path $WorkspaceRoot "cmf-watch-utils"
$WatchAppDir = Join-Path $RepoRoot "watch-app"

# Prefer rustup shims so thumbv7em-none-eabi and llvm-tools are visible
$RustupBin = Join-Path $env:USERPROFILE ".cargo\bin"
if (Test-Path $RustupBin) {
    $env:PATH = "$RustupBin;$env:PATH"
}

Write-Host "==> 1. Verifying sibling repositories..."
if (-not (Test-Path $SdkDir)) {
    throw "Missing sibling repository: $SdkDir (clone https://github.com/fmctools/cmf-watch-sdk)"
}
if (-not (Test-Path $UtilsDir)) {
    throw "Missing sibling repository: $UtilsDir (clone https://github.com/fmctools/cmf-watch-utils)"
}
Write-Host "  cmf-watch-sdk   : $SdkDir"
Write-Host "  cmf-watch-utils : $UtilsDir"

$iconPng = Join-Path $WatchAppDir "icon.png"
$iconDir = Join-Path $WatchAppDir "target\icons"
$iconPath = Join-Path $iconDir "opencode.wp2icon"
if (Test-Path $iconPng) {
    Write-Host "==> 2a. Encoding 96x96 app icon -> $iconPath..."
    New-Item -ItemType Directory -Path $iconDir -Force | Out-Null
    Push-Location $SdkDir
    try {
        uv run --locked python -m wp2apps.icon $iconPng $iconPath
        if ($LASTEXITCODE -ne 0) {
            throw "wp2apps.icon failed with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
    $env:WP2_ICON = $iconPath
}

Write-Host "==> 2b. Building Rust watch app (thumbv7em-none-eabi release)..."
Push-Location $WatchAppDir
try {
    cargo build --release --target thumbv7em-none-eabi
    if ($LASTEXITCODE -ne 0) {
        throw "cargo build failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

$sysroot = (rustc --print sysroot).Trim()
$objcopy = Get-ChildItem -Path $sysroot -Recurse -Filter "llvm-objcopy.exe" -ErrorAction SilentlyContinue |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $objcopy) {
    $cmdObjcopy = Get-Command "llvm-objcopy" -ErrorAction SilentlyContinue
    if ($cmdObjcopy) { $objcopy = $cmdObjcopy.Source }
}
if (-not $objcopy) {
    throw "llvm-objcopy not found. Run: rustup component add llvm-tools"
}

$elfPath = Join-Path $WatchAppDir "target\thumbv7em-none-eabi\release\opencode"
$binPath = Join-Path $WatchAppDir "target\OpenCode.bin"
$pkgPath = Join-Path $WatchAppDir "target\OpenCode.wp2app"

Write-Host "==> 3. Converting ELF to raw binary and packing .wp2app..."
& $objcopy -O binary --set-section-flags .data=alloc,load,contents $elfPath $binPath
if ($LASTEXITCODE -ne 0) {
    throw "llvm-objcopy failed with exit code $LASTEXITCODE"
}
if (Test-Path $pkgPath) { Remove-Item -Path $pkgPath -Force }

Push-Location $SdkDir
try {
    uv run --locked wp2apps pack $binPath --elf $elfPath --name "OpenCode" --version $Version --output $pkgPath
    if ($LASTEXITCODE -ne 0) {
        throw "wp2apps pack failed with exit code $LASTEXITCODE"
    }
    Write-Host "==> 4. Package inspection (wp2apps info):"
    uv run --locked wp2apps info $pkgPath
    if ($LASTEXITCODE -ne 0) {
        throw "wp2apps info failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

Write-Host "==> 5. Checking Windows emulator runtime & netsimd (--hci-port $HciPort)..."
$netsimd = $null
if ($env:WP2_NETSIMD -and (Test-Path $env:WP2_NETSIMD)) {
    $netsimd = $env:WP2_NETSIMD
} else {
    $cmdNet = Get-Command "netsimd" -ErrorAction SilentlyContinue
    if ($cmdNet) { $netsimd = $cmdNet.Source }
}
$qemuExe = Join-Path $UtilsDir "runtime\qemu-system-arm.exe"
$compatRom = Join-Path $UtilsDir "runtime\compat.bin"
$norFixture = Join-Path $UtilsDir "fixtures\nor.bin"
$loaderPkg = Join-Path $SdkDir "target\loader.wp2app"

$hasNetsim = [bool]$netsimd
$hasQemu = (Test-Path $qemuExe) -and (Test-Path $compatRom)
$hasFixtures = Test-Path $norFixture
$hasLoader = Test-Path $loaderPkg

Write-Host "  netsimd         : $(if ($hasNetsim) { $netsimd } else { 'NOT FOUND (set WP2_NETSIMD or add Android SDK emulator to PATH)' })"
Write-Host "  QEMU runtime    : $(if ($hasQemu) { $qemuExe } else { 'NOT FOUND (extract cmf-emulator-windows-x64 + wp2-rom into ..\cmf-watch-utils\runtime)' })"
Write-Host "  NOR fixture     : $(if ($hasFixtures) { $norFixture } else { 'NOT FOUND (run cmf-watch-utils emu prepare-fixtures)' })"
Write-Host "  loader.wp2app   : $(if ($hasLoader) { $loaderPkg } else { 'NOT BUILT YET (build wp2-loader in ..\cmf-watch-sdk)' })"

Write-Host ""
Write-Host "==> Safe Emulator-Only Launch Sequence (--hci-port $HciPort, ZERO physical BLE):"
Write-Host "  1. Start virtual BLE controller:"
Write-Host "     netsimd --instance 71 --hci-port $HciPort --no-cli-ui --no-web-ui"
Write-Host "  2. Boot patched wp2-stock (1.0.0.73) NOR in QEMU attached to --hci-port $HciPort (see ..\cmf-watch-sdk\docs\emulator-windows.md)"
Write-Host "  3. Install loader + OpenCode over virtual BLE:"
Write-Host "     Set-Location '$SdkDir'"
Write-Host "     uv run --locked wp2apps install target\loader.wp2app --hci-port $HciPort"
Write-Host "     uv run --locked wp2apps install '$pkgPath' --hci-port $HciPort"
Write-Host "     uv run --locked wp2apps list --hci-port $HciPort"
Write-Host "  4. Start OpenCode & Bridge in emulator mode (WATCH_TRANSPORT=wp2apps_emu, WP2APPS_HCI_PORT=$HciPort):"
Write-Host "     .\scripts\start-opencode.ps1"
Write-Host "     .\scripts\start-bridge.ps1"
Write-Host "  5. On the emulated watch: open Apps (list style) -> Custom Apps -> OpenCode."

if ($LaunchNetsim) {
    if (-not $hasNetsim) {
        throw "Cannot launch netsimd because netsimd.exe was not found. See docs\emulator-quickstart.md."
    }
    Write-Host "==> Launching netsimd on --hci-port $HciPort..."
    & $netsimd --instance 71 --hci-port $HciPort --no-cli-ui --no-web-ui
}
