<#
.SYNOPSIS
    One-Command Automated Regression & Functional Test Runner for Elderly Care GPS (Windows PowerShell).
.DESCRIPTION
    Runs:
      1. SQLite integrity_check + Real GPS SHA-256 baseline check
      2. Backend pytest (Unit + API + WS + Geofencing + Prolonged Absence + Scenario Builder + Audit + 10-Scenario Functional Suite)
      3. Frontend Vitest Unit Tests
      4. Frontend TypeScript Check + Vite Production Build
      5. Live Playwright Chrome E2E Functional Suite (if Frontend/Backend servers are reachable)
      6. Post-test Real GPS SHA-256 integrity verification (guarantees 0 real records touched)
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "  ELDERLY CARE GPS - AUTOMATED REGRESSION TEST RUNNER" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# 1. Pre-check DB integrity & Real GPS SHA-256
Write-Host "`n[1/6] Checking SQLite integrity & Real GPS SHA-256 baseline..." -ForegroundColor Yellow
Set-Location $Backend
$PreHash = & ".\.venv\Scripts\python.exe" -c "import hashlib, sqlite3; c=sqlite3.connect('elderly_care_gps.db').cursor(); assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; rows=c.execute('SELECT id,device_id,latitude,longitude,accuracy_m,recorded_at FROM location_records WHERE is_simulated=0 ORDER BY id').fetchall(); print(f'{len(rows)}|{hashlib.sha256(str(rows).encode()).hexdigest()}')"
if ($LASTEXITCODE -ne 0) { throw "Pre-check DB integrity FAILED!" }
Write-Host "  Baseline Real GPS (count|sha256): $PreHash" -ForegroundColor Green

# 2. Backend Pytest
Write-Host "`n[2/6] Running Backend Pytest Suite..." -ForegroundColor Yellow
& ".\.venv\Scripts\pytest.exe" -v
if ($LASTEXITCODE -ne 0) { throw "Backend pytest FAILED!" }

# 3. Frontend Vitest
Write-Host "`n[3/6] Running Frontend Vitest Suite..." -ForegroundColor Yellow
Set-Location $Frontend
npm test -- --run
if ($LASTEXITCODE -ne 0) { throw "Frontend vitest FAILED!" }

# 4. Frontend TypeScript + Vite Production Build
Write-Host "`n[4/6] Running Frontend TypeScript Check & Production Build..." -ForegroundColor Yellow
npm run build
if ($LASTEXITCODE -ne 0) { throw "Frontend production build FAILED!" }

# 5. Live Playwright Functional E2E (if Backend health is up)
Write-Host "`n[5/6] Running Live Playwright Functional E2E Suite..." -ForegroundColor Yellow
$ServerUp = $false
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/gps/health" -TimeoutSec 3
    if ($health.status -eq "ok") { $ServerUp = $true }
} catch { $ServerUp = $false }

if ($ServerUp) {
    node ".\e2e\automated_functional_e2e.mjs"
    if ($LASTEXITCODE -ne 0) { throw "Playwright Functional E2E FAILED!" }
} else {
    Write-Host "  [SKIPPED] Live Backend (127.0.0.1:8000) is not running. Start servers to include live E2E." -ForegroundColor DarkYellow
}

# 6. Post-check Real GPS SHA-256
Write-Host "`n[6/6] Verifying Post-Test Real GPS SHA-256 Integrity..." -ForegroundColor Yellow
Set-Location $Backend
$PostHash = & ".\.venv\Scripts\python.exe" -c "import hashlib, sqlite3; c=sqlite3.connect('elderly_care_gps.db').cursor(); assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; rows=c.execute('SELECT id,device_id,latitude,longitude,accuracy_m,recorded_at FROM location_records WHERE is_simulated=0 ORDER BY id').fetchall(); print(f'{len(rows)}|{hashlib.sha256(str(rows).encode()).hexdigest()}')"
if ($PreHash -ne $PostHash) {
    throw "CRITICAL: Real GPS checksum changed! Before=$PreHash After=$PostHash"
}
Write-Host "  Post-Test Real GPS matches baseline 100%: $PostHash" -ForegroundColor Green

Write-Host "`n==========================================================" -ForegroundColor Green
Write-Host "  ALL AUTOMATED TESTS PASSED!" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
