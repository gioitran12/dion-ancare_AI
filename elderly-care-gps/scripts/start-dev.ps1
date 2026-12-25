$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "=== Khoi dong Elderly Care GPS Tracking Module ===" -ForegroundColor Cyan

if (-not (Test-Path "$Root\.env")) {
    Copy-Item "$Root\.env.example" "$Root\.env"
}

Write-Host "Khoi dong Backend FastAPI tai http://127.0.0.1:8000 ..." -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$Root\backend'; .\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload"
)

Write-Host "Khoi dong Frontend Vite tai http://localhost:5173 ..." -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$Root\frontend'; npm run dev"
)

Write-Host "`nDia chi truy cap:" -ForegroundColor Cyan
Write-Host "  - Ung dung Web:  http://localhost:5173"
Write-Host "  - Swagger UI:    http://127.0.0.1:8000/docs"
Write-Host "  - Health Check:  http://127.0.0.1:8000/api/v1/gps/health"
