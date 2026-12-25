<#
.SYNOPSIS
    Launch FreePlay in single-command DEMO_MODE (Windows PowerShell).
.DESCRIPTION
    Seeds a separate fictional SQLite database (backend\freeplay_demo.db, never freeplay.db),
    verifies frontend\dist\index.html exists, sets DEMO_MODE environment variables for this
    process only (without modifying backend\.env), and starts single-worker Uvicorn on port 8000.
.PARAMETER Reseed
    Force deleting and recreating backend\freeplay_demo.db before startup.
.PARAMETER AllowLiveSend
    Set DEMO_ALLOW_LIVE_SEND=true so manual test-channel sends (max 3 games/call) are allowed.
    By default, live sends and bot channels are forced OFF.
.PARAMETER Port
    TCP port for Uvicorn on 127.0.0.1 (default: 8000).
.PARAMETER SoonestHours
    Hours until the soonest full game expires when seeding (default: 12, must be < 24).
#>
[CmdletBinding()]
param(
    [switch]$Reseed,
    [switch]$AllowLiveSend,
    [int]$Port = 8000,
    [double]$SoonestHours = 12
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendIndex = Join-Path $RepoRoot "frontend\dist\index.html"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$UvicornExe = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"
$SeedScript = Join-Path $RepoRoot "scripts\seed_demo.py"
$DemoDbPath = Join-Path $BackendDir "freeplay_demo.db"

if (-not (Test-Path -LiteralPath $FrontendIndex -PathType Leaf)) {
    Write-Host "ERROR: Built frontend not found at $FrontendIndex" -ForegroundColor Red
    Write-Host "Build it first with:" -ForegroundColor Yellow
    Write-Host "  cd frontend; npm ci; npm run build"
    exit 1
}

if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
    Write-Host "ERROR: Python virtualenv not found at $PythonExe" -ForegroundColor Red
    Write-Host "Create it first with:" -ForegroundColor Yellow
    Write-Host "  cd backend; py -3.13 -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt"
    exit 1
}

if ($Reseed -or -not (Test-Path -LiteralPath $DemoDbPath -PathType Leaf)) {
    Write-Host "Seeding fictional demo database at $DemoDbPath (soonest=${SoonestHours}h) ..." -ForegroundColor Cyan
    & $PythonExe $SeedScript --db-path $DemoDbPath --reset --soonest-hours $SoonestHours
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

$env:DEMO_MODE = "true"
$env:DEMO_ALLOW_LIVE_SEND = if ($AllowLiveSend) { "true" } else { "false" }
$env:DATABASE_URL = "sqlite:///./freeplay_demo.db"
$env:ENABLE_SCHEDULER = "false"
$env:SERVE_FRONTEND = "true"

if (-not $AllowLiveSend) {
    $env:ENABLE_TELEGRAM = "false"
    $env:ENABLE_DISCORD = "false"
}

$ModeLabel = if ($AllowLiveSend) { "DEMO_MODE + LIVE TEST CHANNELS (max 3 games/call)" } else { "OFFLINE DEMO_MODE (channels disabled)" }
Write-Host ""
Write-Host "Starting FreePlay: $ModeLabel" -ForegroundColor Green
Write-Host "Demo DB : $DemoDbPath (never touches freeplay.db)"
Write-Host "Portal  : http://127.0.0.1:$Port"
Write-Host "Stop    : Press Ctrl+C"
Write-Host ""

Push-Location $BackendDir
try {
    & $UvicornExe app.main:app --host 127.0.0.1 --port $Port
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
