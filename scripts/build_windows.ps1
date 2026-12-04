$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "==> 1/3 Building React frontend..." -ForegroundColor Cyan
Set-Location (Join-Path $Root "frontend")
npm install
npm run build

Write-Host "==> 2/3 Building Python sidecar (PyInstaller) + Icons..." -ForegroundColor Cyan
$VenvPy = Join-Path $Root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    throw "未找到 backend\.venv，请先创建后端虚拟环境并安装依赖。"
}
& $VenvPy (Join-Path $Root "scripts\build_sidecar.py")

Write-Host "==> 3/3 Building Tauri v2 Desktop App (Windows)..." -ForegroundColor Cyan
if (Test-Path "C:\msys64\mingw64\bin") {
    $env:PATH = "C:\msys64\mingw64\bin;" + $env:PATH
}
Set-Location (Join-Path $Root "desktop")
npm install
npm run build

Write-Host "`nDone! Installers located under desktop\src-tauri\target\release\bundle\" -ForegroundColor Green
