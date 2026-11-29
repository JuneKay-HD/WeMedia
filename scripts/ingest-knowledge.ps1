param(
    [string]$Path = "data\knowledge"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BackendRoot = Join-Path $ProjectRoot "backend"
$PythonExecutable = Join-Path $BackendRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $PythonExecutable)) {
    throw "Backend virtual environment is missing. Run scripts\start-backend.ps1 first."
}

$KnowledgePath = $Path
if (-not [System.IO.Path]::IsPathRooted($KnowledgePath)) {
    $KnowledgePath = Join-Path $ProjectRoot $KnowledgePath
}

Set-Location $BackendRoot
& $PythonExecutable -m app.cli.ingest_knowledge --path $KnowledgePath
if ($LASTEXITCODE -ne 0) {
    throw "Knowledge ingestion failed."
}
