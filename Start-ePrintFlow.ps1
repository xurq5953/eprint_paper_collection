$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false"

$LocalDir = Join-Path $ProjectRoot "local"
$LocalDataDir = Join-Path $LocalDir "data"
$LocalLogsDir = Join-Path $LocalDir "logs"
$LocalEnv = Join-Path $LocalDir ".env"
$LegacyEnv = Join-Path $ProjectRoot ".env"
$ExampleEnv = Join-Path $ProjectRoot ".env.example"
$InterestDirection = Join-Path $LocalDataDir "interest_direction.md"

New-Item -ItemType Directory -Force -Path $LocalDataDir | Out-Null
New-Item -ItemType Directory -Force -Path $LocalLogsDir | Out-Null

if (-not (Test-Path $LocalEnv)) {
    if (Test-Path $LegacyEnv) {
        Write-Host "Migrating existing .env to local/.env..."
        Copy-Item -Path $LegacyEnv -Destination $LocalEnv
    } elseif (Test-Path $ExampleEnv) {
        Write-Host "Creating local/.env from .env.example..."
        Copy-Item -Path $ExampleEnv -Destination $LocalEnv
    }
}

if (-not (Test-Path $InterestDirection)) {
    "Example interests: post-quantum cryptography, fully homomorphic encryption, zero-knowledge proofs." | Set-Content -Path $InterestDirection -Encoding UTF8
}

$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating local Python virtual environment..."
    python -m venv .venv
}

Write-Host "Installing or refreshing project dependencies..."
& $VenvPython -m pip install -e .

Write-Host ""
Write-Host "Starting ePrint Flow at http://localhost:8501"
Write-Host "Close this window to stop the web app."
& $VenvPython -m streamlit run "src\eprint_flow\review_app.py" --server.port 8501
