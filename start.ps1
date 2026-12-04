$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$VenvPy = Join-Path $Backend ".venv\Scripts\python.exe"

Write-Host "=== Keeper Desk · CoC 7e x Antigravity ACP ===" -ForegroundColor Cyan

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating Python venv and installing backend dependencies..."
    Push-Location $Backend
    python -m venv .venv
    & $VenvPy -m pip install -q fastapi "uvicorn[standard]" mcp openpyxl pydantic httpx
    Pop-Location
}

if (-not (Test-Path (Join-Path $Frontend "dist\index.html"))) {
    Write-Host "Building frontend..."
    Push-Location $Frontend
    if (-not (Test-Path "node_modules")) { npm install }
    npm run build
    Pop-Location
}

Write-Host "Starting Keeper Desk at http://127.0.0.1:8765 ..." -ForegroundColor Green
Start-Process "http://127.0.0.1:8765"
Push-Location $Backend
& $VenvPy -m uvicorn app.main:app --host 127.0.0.1 --port 8765
Pop-Location
