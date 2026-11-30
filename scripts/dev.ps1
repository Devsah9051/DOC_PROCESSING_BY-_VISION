#Requires -Version 5.1
<#
.SYNOPSIS
  Launch the EGCA frontend (Vite, :5173) and backend (FastAPI/uvicorn, :8000)
  simultaneously, then verify the frontend<->backend connection.

.DESCRIPTION
  1. Loads .env from the repo root (if present) and fills safe defaults.
  2. Installs frontend deps (npm install) when node_modules is missing.
  3. Opens the backend in a new PowerShell window (uvicorn on :8000).
  4. Opens the frontend in a new PowerShell window (vite on :5173).
  5. Polls both until reachable, then verifies the connection:
       - backend  GET /health                -> 200, status "ok"
       - frontend GET /                      -> 200
       - CORS     GET /health  (Origin 5173) -> Access-Control-Allow-Origin echoes 5173
       - preflight OPTIONS /upload           -> Access-Control-Allow-Origin echoes 5173
  Each service keeps running in its own window after this script exits.
  Close a window (or Ctrl+C in it) to stop that service.

.PARAMETER NoInstall
  Skip the npm install step.

.PARAMETER TimeoutSec
  Max seconds to wait for each service to become reachable (default 90).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
#>
param(
  [switch]$NoInstall,
  [int]$TimeoutSec = 90
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$frontendDir = Join-Path $root "frontend"
$backendUrl = "http://localhost:8000"
$frontendUrl = "http://localhost:5173"
$origin = "http://localhost:5173"

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [PASS] $msg" -ForegroundColor Green }
function Write-Fail($msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red }

# ---- 1. Load .env + defaults ------------------------------------------------
Write-Step "Loading environment"
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') {
      Set-Item -Path "env:$($matches[1].Trim())" -Value $matches[2].Trim()
    }
  }
  Write-Host "  loaded $envFile"
} else {
  Write-Host "  no .env found (using defaults)" -ForegroundColor Yellow
}

if (-not $env:DATABASE_URL) {
  $env:DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/egca"
  Write-Host "  DATABASE_URL defaulted -> $($env:DATABASE_URL)" -ForegroundColor Yellow
}

# Resolve a Python interpreter: prefer the project venv, fall back to uv.
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (Test-Path $venvPy) {
  $py = $venvPy
} else {
  $uv = Get-Command uv -ErrorAction SilentlyContinue
  if (-not $uv) { throw "No .venv found and 'uv' not on PATH. Run 'uv sync' first." }
  $py = "uv run python"
}
Write-Host "  python -> $py"

# Ensure a SEAL_KEY exists (needed by the pipeline at upload time).
if (-not $env:SEAL_KEY) {
  Write-Host "  generating SEAL_KEY" -ForegroundColor Yellow
  $gen = "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; import base64; print(base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode())"
  $env:SEAL_KEY = (& $py -c $gen | Select-Object -First 1)
  if (-not $env:SEAL_KEY) { throw "Failed to generate SEAL_KEY." }
}

# ---- 2. Frontend deps -------------------------------------------------------
if (-not $NoInstall -and -not (Test-Path (Join-Path $frontendDir "node_modules"))) {
  Write-Step "Installing frontend dependencies (npm install)"
  Push-Location $frontendDir
  try { & npm install } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw "npm install failed." }
}

# ---- 3 + 4. Launch both services in their own windows -----------------------
Write-Step "Launching backend (uvicorn :8000) and frontend (vite :5173)"

$backendInner = "`$env:DATABASE_URL='$($env:DATABASE_URL)'; " +
                "`$env:SEAL_KEY='$($env:SEAL_KEY)'; " +
                "`$env:PYTHONPATH='$root'; " +
                "& '$py' -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
Start-Process powershell -ArgumentList "-NoExit","-NoProfile","-Command",$backendInner -WorkingDirectory $root | Out-Null

$frontendInner = "npm run dev"
Start-Process powershell -ArgumentList "-NoExit","-NoProfile","-Command",$frontendInner -WorkingDirectory $frontendDir | Out-Null

# ---- 5. Wait for both to be reachable --------------------------------------
function Wait-Reachable($url, $timeoutSec, $label) {
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  while ((Get-Date) -lt $deadline) {
    try {
      $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
      if ($r.StatusCode -eq 200) { Write-Ok "$label reachable ($url)"; return $true }
    } catch { Start-Sleep -Milliseconds 500 }
  }
  Write-Fail "$label not reachable within ${timeoutSec}s ($url)"
  return $false
}

$backendUp  = Wait-Reachable "$backendUrl/health"  $TimeoutSec "backend"
$frontendUp = Wait-Reachable "$frontendUrl/"        $TimeoutSec "frontend"

# ---- 6. Verify the frontend<->backend connection ---------------------------
Write-Step "Verifying frontend <-> backend connection"
$connOk = $true

if ($backendUp) {
  # 6a. Health payload
  try {
    $h = Invoke-RestMethod -Uri "$backendUrl/health" -TimeoutSec 5
    if ($h.status -eq "ok") { Write-Ok "backend /health status = ok" }
    else { Write-Fail "backend /health status = $($h.status)"; $connOk = $false }
  } catch { Write-Fail "backend /health request failed: $_"; $connOk = $false }

  # 6b. CORS allows the frontend origin (actual request)
  try {
    $r = Invoke-WebRequest -Uri "$backendUrl/health" -Headers @{ Origin = $origin } -UseBasicParsing -TimeoutSec 5
    $allow = $r.Headers["Access-Control-Allow-Origin"]
    if ($allow -eq $origin) { Write-Ok "CORS allows origin $origin" }
    else { Write-Fail "Access-Control-Allow-Origin = '$allow' (expected '$origin')"; $connOk = $false }
  } catch { Write-Fail "CORS check failed: $_"; $connOk = $false }

  # 6c. CORS preflight for the upload endpoint the UI uses
  try {
    $pre = Invoke-WebRequest -Uri "$backendUrl/upload" -Method Options `
      -Headers @{ Origin = $origin; "Access-Control-Request-Method" = "POST" } `
      -UseBasicParsing -TimeoutSec 5
    $allow = $pre.Headers["Access-Control-Allow-Origin"]
    if ($allow -eq $origin) { Write-Ok "preflight OPTIONS /upload allows origin $origin" }
    else { Write-Fail "preflight Access-Control-Allow-Origin = '$allow'"; $connOk = $false }
  } catch { Write-Fail "preflight check failed: $_"; $connOk = $false }
} else {
  $connOk = $false
}

# ---- Summary ---------------------------------------------------------------
Write-Host ""
if ($backendUp -and $frontendUp -and $connOk) {
  Write-Host "All checks passed. Frontend <-> backend connection is healthy." -ForegroundColor Green
  Write-Host "  Frontend : $frontendUrl"
  Write-Host "  Backend  : $backendUrl  (health: $backendUrl/health)"
  Write-Host "  Stop     : close each service window (or Ctrl+C in it)."
  exit 0
} else {
  Write-Host "One or more checks failed. See [FAIL] lines above." -ForegroundColor Red
  Write-Host "  Frontend up: $frontendUp | Backend up: $backendUp | Connection ok: $connOk"
  exit 1
}