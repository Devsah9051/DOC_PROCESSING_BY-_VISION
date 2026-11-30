#Requires -Version 5.1
<#
.SYNOPSIS
  Run the EGCA backend (FastAPI :8000) and frontend (Vite :5173) together in ONE
  terminal, with dependency management, port-conflict handling, and connection
  verification. Stops both services on Ctrl+C.

.DESCRIPTION
  1. Ensures deps: `uv sync` (backend) and `npm install` (frontend) when missing.
  2. Optionally frees ports 8000/5173 (-Kill).
  3. Loads .env (if present), defaults DATABASE_URL, generates SEAL_KEY if absent.
  4. Starts backend + frontend as background processes (logs in %TEMP%\egca-dev).
  5. Waits until both are reachable, then verifies health + CORS.
  6. Keeps running until Ctrl+C, then terminates both process trees.

.PARAMETER Kill
  Kill any process already listening on the ports before starting.

.PARAMETER NoInstall
  Skip dependency installation.

.PARAMETER VerifyOnly
  Start, verify, then stop and exit (for CI / smoke tests).

.PARAMETER TimeoutSec
  Max seconds to wait for each service (default 90).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\dev-all.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\dev-all.ps1 -Kill -VerifyOnly
#>
param(
  [switch]$Kill,
  [switch]$NoInstall,
  [switch]$VerifyOnly,
  [int]$TimeoutSec = 90
)

$ErrorActionPreference = "Stop"
$root       = Split-Path -Parent $PSScriptRoot
$frontendDir= Join-Path $root "frontend"
$backendUrl = "http://localhost:8000"
$frontendUrl= "http://localhost:5173"
$origin     = "http://localhost:5173"
$logDir     = Join-Path $env:TEMP "egca-dev"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# Node may not be on a stale PATH; prepend the default install dir.
if (Test-Path "C:\Program Files\nodejs") { $env:Path = "C:\Program Files\nodejs;" + $env:Path }

function Write-Step($m){ Write-Host "==> $m" -ForegroundColor Cyan }
function Write-Ok($m){ Write-Host "  [PASS] $m" -ForegroundColor Green }
function Write-Fail($m){ Write-Host "  [FAIL] $m" -ForegroundColor Red }

function Invoke-Native {
  param([Parameter(Mandatory)][string]$FilePath, [string[]]$Args = @())
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $FilePath @Args 2>&1 | Out-Null; return $LASTEXITCODE }
  finally { $ErrorActionPreference = $prev }
}

function Stop-Port([int]$port){
  $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if(-not $c){ return }
  $c | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
    if($_ -le 4){ return }
    try { Stop-Process -Id $_ -Force -ErrorAction Stop; Write-Host "  freed port $port (PID $_)" } catch {}
  }
  Start-Sleep -Milliseconds 400
}

# ---- 1. Dependencies --------------------------------------------------------
if(-not $NoInstall){
  Write-Step "Ensuring backend deps (uv sync)"
  if((Invoke-Native "uv" @("sync")) -ne 0){ throw "uv sync failed" }

  if(-not (Test-Path (Join-Path $frontendDir "node_modules"))){
    Write-Step "Installing frontend deps (npm install)"
    Push-Location $frontendDir
    try { $ec = Invoke-Native "npm" @("install") } finally { Pop-Location }
    if($ec -ne 0){ throw "npm install failed" }
    # npm >=11 blocks esbuild postinstall; approve it so Vite works.
    Invoke-Native "npm" @("--prefix",$frontendDir,"install-scripts","approve","esbuild") | Out-Null
  }
}

# ---- 2. Free ports ----------------------------------------------------------
if($Kill){
  Write-Step "Freeing ports 8000, 5173"
  Stop-Port 8000; Stop-Port 5173
}

# ---- 3. Environment ---------------------------------------------------------
Write-Step "Loading environment"
$envFile = Join-Path $root ".env"
if(Test-Path $envFile){
  Get-Content $envFile | ForEach-Object {
    if($_ -match '^\s*([^#=]+)=(.*)$'){ Set-Item -Path "env:$($matches[1].Trim())" -Value $matches[2].Trim() }
  }
}
if(-not $env:DATABASE_URL){ $env:DATABASE_URL = "postgresql://postgres:password@localhost:5432/egca" }
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if(Test-Path $venvPy){ $py = $venvPy } else { $py = "uv run python" }
if(-not $env:SEAL_KEY){
  $gen = "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; import base64; print(base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode())"
  $env:SEAL_KEY = (& $py -c $gen | Select-Object -First 1)
}
$env:PYTHONPATH = $root

# ---- 4. Start both ----------------------------------------------------------
Write-Step "Starting backend (:8000) and frontend (:5173)"
$backend = Start-Process -FilePath $py -PassThru -WindowStyle Hidden `
  -ArgumentList "-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8000" `
  -RedirectStandardOutput (Join-Path $logDir "backend.out.log") `
  -RedirectStandardError  (Join-Path $logDir "backend.err.log") -WorkingDirectory $root

$frontend = Start-Process -FilePath "npm.cmd" -PassThru -WindowStyle Hidden `
  -ArgumentList "--prefix","frontend","run","dev" `
  -RedirectStandardOutput (Join-Path $logDir "frontend.out.log") `
  -RedirectStandardError  (Join-Path $logDir "frontend.err.log") -WorkingDirectory $root

# ---- 5. Wait + verify -------------------------------------------------------
function Wait-Reachable($url,$label){
  $deadline=(Get-Date).AddSeconds($TimeoutSec)
  while((Get-Date) -lt $deadline){
    try { if((Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 20).StatusCode -eq 200){ Write-Ok "$label reachable"; return $true } } catch {}
    Start-Sleep -Milliseconds 500
  }
  Write-Fail "$label not reachable in ${TimeoutSec}s"; return $false
}

$backendUp  = Wait-Reachable "$backendUrl/health" "backend"
$frontendUp = Wait-Reachable "$frontendUrl/" "frontend"

$connOk = $true
if($backendUp){
  try{
    $r=Invoke-WebRequest -Uri "$backendUrl/health" -Headers @{Origin=$origin} -UseBasicParsing -TimeoutSec 20
    if($r.Headers["Access-Control-Allow-Origin"] -eq $origin){ Write-Ok "CORS allows $origin" } else { Write-Fail "CORS header mismatch"; $connOk=$false }
  } catch { Write-Fail "CORS check: $_"; $connOk=$false }
}

Write-Host ""
if($backendUp -and $frontendUp -and $connOk){
  Write-Host "Frontend <-> backend connection healthy." -ForegroundColor Green
  Write-Host "  Frontend : $frontendUrl"
  Write-Host "  Backend  : $backendUrl (health: $backendUrl/health)"
  Write-Host "  Logs     : $logDir"
}else{
  Write-Host "One or more checks failed (see [FAIL] above). Logs: $logDir" -ForegroundColor Red
}

# ---- 6. Keep alive or exit --------------------------------------------------
$exitCode = 0
try{
  if($VerifyOnly){
    $exitCode = if($backendUp -and $frontendUp -and $connOk){ 0 } else { 1 }
  } else {
    Write-Host "Press Ctrl+C to stop both services..." -ForegroundColor Yellow
    while($true){ Start-Sleep -Seconds 1 }
  }
} finally {
  Write-Step "Stopping services"
  foreach($p in @($backend,$frontend)){
    if($p -and -not $p.HasExited){
      Invoke-Native "taskkill" @("/PID",$p.Id,"/T","/F") | Out-Null
    }
  }
}
exit $exitCode