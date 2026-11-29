param([ValidateSet("worker", "scheduler")][string]$Service = "worker")
$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Push-Location (Join-Path $ProjectRoot "backend")
try {
    & .\.venv\Scripts\python.exe -m "app.cli.$Service"
    if ($LASTEXITCODE -ne 0) { throw "$Service exited with code $LASTEXITCODE" }
} finally { Pop-Location }
