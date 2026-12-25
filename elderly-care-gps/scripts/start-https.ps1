$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$CertFile = Join-Path $Root "certs\dev-cert.pem"
$KeyFile = Join-Path $Root "certs\dev-key.pem"

if (-not (Test-Path $CertFile) -or -not (Test-Path $KeyFile)) {
    Write-Host "[!] Chua tim thay chung chi HTTPS trong thu muc certs/." -ForegroundColor Red
    Write-Host "Hay chay .\scripts\setup-https.ps1 truoc." -ForegroundColor Yellow
    exit 1
}

Write-Host "Khoi dong Backend FastAPI tai http://127.0.0.1:8000 ..." -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$Root\backend'; .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload"
)

Write-Host "Khoi dong Frontend Vite HTTPS (proxy /api va /ws -> wss) tai https://localhost:5173 ..." -ForegroundColor Green
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$Root\frontend'; `$env:VITE_HTTPS='true'; npm run dev"
)

$lanIps = @(
    Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
        Select-Object -ExpandProperty IPAddress
)
Write-Host "`nDia chi truy cap HTTPS:" -ForegroundColor Cyan
Write-Host "  - Laptop:     https://localhost:5173"
foreach ($ip in $lanIps) {
    Write-Host "  - Smartphone: https://${ip}:5173/tracker"
}
