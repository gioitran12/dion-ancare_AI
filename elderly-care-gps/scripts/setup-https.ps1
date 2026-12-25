$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$CertDir = Join-Path $Root "certs"

Write-Host "=== Thiet lap HTTPS Local Mien Phi cho Kiem thu Smartphone ===" -ForegroundColor Cyan

# 1. Kiem tra mkcert (ho tro ca truong hop vua cai qua winget chua mo lai terminal)
$mkcertCmd = Get-Command mkcert -ErrorAction SilentlyContinue
if ($mkcertCmd) {
    $mkcertExe = $mkcertCmd.Source
} else {
    $found = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet" -Recurse -Filter "mkcert*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) {
        $mkcertExe = $found.FullName
    } else {
        Write-Host "[!] Chua cai dat mkcert." -ForegroundColor Yellow
        Write-Host "Hay chay lenh sau trong PowerShell:"
        Write-Host "    winget install FiloSottile.mkcert" -ForegroundColor Green
        Write-Host "Sau khi cai xong, mo lai PowerShell va chay lai: .\scripts\setup-https.ps1"
        exit 1
    }
}

# 2. Tu dong phat hien IP LAN (uu tien Wi-Fi truoc)
$lanIps = @(
    Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object {
            $_.IPAddress -notlike '127.*' -and
            $_.IPAddress -notlike '169.254.*' -and
            $_.PrefixOrigin -ne 'WellKnown'
        } |
        Sort-Object @{Expression = { $_.InterfaceAlias -like '*Wi-Fi*' }; Descending = $true } |
        Select-Object -ExpandProperty IPAddress
)

New-Item -ItemType Directory -Force -Path $CertDir | Out-Null

Write-Host "1. Cai dat local CA (mkcert -install)..." -ForegroundColor Cyan
& $mkcertExe -install

$hosts = @("localhost", "127.0.0.1", "::1") + $lanIps
Write-Host "2. Tao chung chi HTTPS cho: $($hosts -join ', ')" -ForegroundColor Cyan
& $mkcertExe -cert-file "$CertDir\dev-cert.pem" -key-file "$CertDir\dev-key.pem" @hosts

# 3. Chi sao chep chung chi CONG KHAI (rootCA.pem / rootCA.crt), TUYET DOI KHONG sao chep rootCA-key.pem
$caroot = (& $mkcertExe -CAROOT).Trim()
if (Test-Path "$caroot\rootCA.pem") {
    Copy-Item "$caroot\rootCA.pem" "$CertDir\rootCA.pem" -Force
    Copy-Item "$caroot\rootCA.pem" "$CertDir\rootCA.crt" -Force
    Write-Host "[OK] Da sao chep chung chi cong khai CA vao: $CertDir\rootCA.crt (va rootCA.pem)" -ForegroundColor Green
}

Write-Host "`n=== HOAN TAT ===" -ForegroundColor Green
Write-Host "Buoc tiep theo de tin cay chung chi tren Smartphone:"
Write-Host "  1. Gui file '$CertDir\rootCA.pem' sang dien thoai (USB / Wi-Fi / email noi bo)."
Write-Host "  2. Android: Cai dat -> Bao mat -> Ma hoa & thong tin xac thuc -> Cai dat chung chi -> Chung chi CA -> chon rootCA.pem."
Write-Host "  3. iOS: Cai dat ho so -> Cai dat chung -> Gioi thieu -> Cai dat tin cay chung chi -> Bat tin cay cho mkcert."
Write-Host "  4. Chay he thong o che do HTTPS bang lenh: .\scripts\start-https.ps1"
if ($lanIps.Count -gt 0) {
    Write-Host "  5. Mo tren smartphone: https://$($lanIps[0]):5173/tracker" -ForegroundColor Cyan
}
