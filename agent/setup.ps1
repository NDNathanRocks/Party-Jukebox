# One-time setup of the Python environment for the agent (and the server, for local dev).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root ".venv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    Write-Host "Creating virtual environment in $venv"
    py -3 -m venv $venv
}
& (Join-Path $venv "Scripts\python.exe") -m pip install --upgrade pip | Out-Null
& (Join-Path $venv "Scripts\python.exe") -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")
$envFile = Join-Path $PSScriptRoot "agent.env"
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $PSScriptRoot "agent.env.example") $envFile
    Write-Host "Created agent\agent.env. Open it and paste SERVER_URL and AGENT_TOKEN." -ForegroundColor Yellow
}
Write-Host "Agent ready. Run start-agent.cmd" -ForegroundColor Green
