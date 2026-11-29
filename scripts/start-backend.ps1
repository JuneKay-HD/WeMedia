param(
    [switch]$ForceInstall
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BackendRoot = Join-Path $ProjectRoot "backend"
$VirtualEnv = Join-Path $BackendRoot ".venv"
$PythonExecutable = Join-Path $VirtualEnv "Scripts\python.exe"

Set-Location $BackendRoot

if (-not (Test-Path -LiteralPath $PythonExecutable)) {
    Write-Host "[setup] Creating Python virtual environment..."
    python -m venv $VirtualEnv
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create the Python virtual environment."
    }
}

# A normal start should not contact PyPI. Install only when a required runtime
# dependency is missing, or when -ForceInstall is explicitly supplied.
& $PythonExecutable -c "import dashscope, fastapi, httpx, langgraph, pydantic_settings, sqlalchemy, uvicorn" 2>$null
$DependenciesReady = $LASTEXITCODE -eq 0

if ($ForceInstall -or -not $DependenciesReady) {
    Write-Host "[setup] Installing backend dependencies..."
    & $PythonExecutable -m pip install `
        --disable-pip-version-check `
        --no-build-isolation `
        -e "."
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency installation failed. Check the network or package index, then retry with -ForceInstall."
    }
} else {
    Write-Host "[setup] Backend dependencies are ready; skipping installation."
}

& $PythonExecutable -m app.cli.schema
if ($LASTEXITCODE -ne 0) {
    throw "Schema not ready. Back up the database, then run python -m alembic upgrade head from backend/."
}

Write-Host "[start] API:  http://localhost:8000"
Write-Host "[start] Docs: http://localhost:8000/docs"
& $PythonExecutable -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
