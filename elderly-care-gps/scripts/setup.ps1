$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "=== Thiet lap moi truong Elderly Care GPS Tracking Module (Phase 1) ===" -ForegroundColor Cyan

# 1. Copy .env if missing
if (-not (Test-Path "$Root\.env")) {
    Copy-Item "$Root\.env.example" "$Root\.env"
    Write-Host "[OK] Da tao file .env tu .env.example" -ForegroundColor Green
} else {
    Write-Host "[INFO] File .env da ton tai, giu nguyen." -ForegroundColor Yellow
}

# 2. Setup Python virtual environment & install Backend dependencies
Write-Host "`n--- Cai dat Backend (Python / FastAPI) ---" -ForegroundColor Cyan
Set-Location "$Root\backend"
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
Write-Host "[OK] Backend & SQLite migration san sang." -ForegroundColor Green

# 3. Install Frontend dependencies
Write-Host "`n--- Cai dat Frontend (React / Vite / TypeScript) ---" -ForegroundColor Cyan
Set-Location "$Root\frontend"
npm install
Write-Host "[OK] Frontend dependencies da cai dat xong." -ForegroundColor Green

Write-Host "`n=== Hoan tat cai dat! Chay .\scripts\start-dev.ps1 de khoi dong he thong. ===" -ForegroundColor Cyan
