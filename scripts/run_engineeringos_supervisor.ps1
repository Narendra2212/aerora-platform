$ErrorActionPreference = "Stop"
$workspace = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$env:PYTHONPATH = Join-Path $workspace "src"
python -m aerora.engineeringos_daemon --workspace $workspace
exit $LASTEXITCODE
