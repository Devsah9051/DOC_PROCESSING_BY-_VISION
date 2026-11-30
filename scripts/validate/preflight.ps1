# Preflight stage entrypoint (Windows). Delegates to the cross-platform Python
# implementation so behaviour is identical on Linux/CI.
param()
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = (Resolve-Path (Join-Path $Here "..\..")).Path
Set-Location $Root
$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
& $Python (Join-Path $Here "preflight.py") @args
exit $LASTEXITCODE