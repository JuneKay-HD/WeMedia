param([switch]$Fake, [switch]$Loop, [switch]$Agent)

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$upstreamRoot = Join-Path $projectRoot '.local\social-auto-upload'
$sauPython = Join-Path $upstreamRoot '.venv\Scripts\python.exe'
$sauCli = Join-Path $upstreamRoot 'sau_cli.py'
$runnerPython = Join-Path $projectRoot 'backend\.venv\Scripts\python.exe'

foreach ($requiredPath in @($sauPython, $sauCli, $runnerPython)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) { throw "Missing file: $requiredPath" }
}

$env:SAU_CLI = $sauCli
$env:SAU_PYTHON = $sauPython
$env:SAU_CLI_VERSION = '3847fff01f5434a8a32829833163cd6723cabc59'
$env:SAU_CLI_COMMIT = $env:SAU_CLI_VERSION
$env:SAU_CLI_PATCH = 'douyin-upload-entry-v8'
$env:SAU_NETWORK_DEBUG = '1'
$env:SAU_RELAX_CSP = '1'
$env:SAU_BROWSER_CHANNEL = 'msedge'
# Manual file selection is the fallback for Douyin's uploader refusing
# Playwright-injected files. The runner opens visible Edge and waits for the
# operator to choose the printed video path; the rest stays automated.
$env:SAU_MANUAL_FILE_SELECT = '1'
$env:SAU_HEADED = '1'
$env:SAU_CLI_TIMEOUT_SECONDS = '600'
# Keep the approved source MP4. Transcoding is opt-in only
# (set SAU_NORMALIZE_VIDEO=1 to experiment).
$env:SAU_NORMALIZE_VIDEO = '0'
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $projectRoot '.local\browsers'

if (-not $Fake -and -not $env:APP_LOCAL_RUNNER_ACCOUNTS_FILE) {
    throw 'Set APP_LOCAL_RUNNER_ACCOUNTS_FILE before a real run.'
}
if (-not $Fake -and -not $Agent -and -not $env:APP_LOCAL_RUNNER_TOKEN) {
    throw 'Set APP_LOCAL_RUNNER_TOKEN for a manual run, or use -Agent for browser pairing.'
}

$command = if ($Agent) { 'agent' } elseif ($Loop) { 'run-loop' } else { 'run-once' }
$runnerArgs = @('-m', 'app.cli.local_publisher', $command)
if ($Fake) { $runnerArgs += '--fake' }
Push-Location (Join-Path $projectRoot 'backend')
try {
    & $runnerPython @runnerArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
