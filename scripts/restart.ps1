#Requires -Version 5.1
<#
.SYNOPSIS
  Terminate every process listening on the EGCA ports, then restart both services.

.DESCRIPTION
  1. For each port (default 8000 backend, 5173 frontend) find the owning PID(s)
     via Get-NetTCPConnection and Stop-Process -Force them.
  2. Re-check the port is actually free (warns if not).
  3. Delegate to scripts\dev.ps1, which (re)starts backend + frontend in their
     own windows and verifies the frontend<->backend connection.

.PARAMETER Ports
  Ports to clear. Default: 8000, 5173.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\restart.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\restart.ps1 -Ports 8000,5173,5432
#>
param(
  [int[]]$Ports = @(8000, 5173)
)

$ErrorActionPreference = "Stop"

function Stop-Port([int]$port) {
  $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if (-not $conns) {
    Write-Host "Port $port : already free"
    return
  }

  $procIds = $conns | Select-Object -ExpandProperty OwningProcess -Unique
  foreach ($procId in $procIds) {
    if ($procId -le 4) { continue }   # System / Idle processes
    try {
      $p = Get-Process -Id $procId -ErrorAction Stop
      Write-Host "Port $port : stopping PID $procId ($($p.ProcessName))"
      Stop-Process -Id $procId -Force -ErrorAction Stop
    } catch {
      Write-Host "Port $port : PID $procId already exited"
    }
  }

  Start-Sleep -Milliseconds 500
  $still = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if ($still) {
    Write-Warning "Port $port is STILL in use after kill (check for a restart loop or a child process)."
  } else {
    Write-Host "Port $port : cleared"
  }
}

Write-Host "==> Freeing ports: $($Ports -join ', ')" -ForegroundColor Cyan
foreach ($port in $Ports) { Stop-Port $port }

$devScript = Join-Path $PSScriptRoot "dev.ps1"
if (-not (Test-Path $devScript)) {
  throw "dev.ps1 not found next to restart.ps1 ($devScript)"
}

Write-Host "==> Restarting backend + frontend via dev.ps1" -ForegroundColor Cyan
& $devScript