# EGCA validation gate - local Windows entrypoint.
# Usage: .\validate.ps1          (full: needs Docker + Node for all stages)
#        .\validate.ps1 -Fast     (skip integration + build)
param([switch]$Fast)
$ErrorActionPreference = "Continue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Here
$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
$Args = @((Join-Path $Here "scripts\validate\run_all.py"))
if ($Fast) { $Args += "--fast" }
& $Python @Args
exit $LASTEXITCODE