<#
.SYNOPSIS
    Aerora AD-P24 command centre (Windows wrapper around tools/adp24ctl.py).

.EXAMPLE
    .\tools\adp24.ps1 preflight
    .\tools\adp24.ps1 run worker_inventory
    .\tools\adp24.ps1 run step2 COUNT=20 SEED=1 --smoke
    .\tools\adp24.ps1 run pipeline SCENES=50 SEED=11 BACKEND=isaac WORKERS=2
    .\tools\adp24.ps1 status adp24_pipeline_20261010_101500
#>
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$py = Join-Path $repo '.venv\aerora-mcp\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
& $py (Join-Path $PSScriptRoot 'adp24ctl.py') @args
exit $LASTEXITCODE
