# Generate and trust the localhost certificate used by the Office add-in bridge.
# Run once from an elevated? No admin is needed: the certificate goes to the
# current user's Trusted Root store.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$certDir = Join-Path $root "office-addin\certs"
New-Item -ItemType Directory -Force -Path $certDir | Out-Null

$openssl = (Get-Command openssl.exe -ErrorAction SilentlyContinue).Source
if (-not $openssl) {
    $candidate = Join-Path $env:ProgramFiles "Git\usr\bin\openssl.exe"
    if (Test-Path -LiteralPath $candidate) { $openssl = $candidate }
}
if (-not $openssl) { throw "openssl.exe not found. Install Git for Windows or OpenSSL." }

$cert = Join-Path $certDir "localhost.crt"
$key = Join-Path $certDir "localhost.key"
if ((Test-Path -LiteralPath $cert) -and (Test-Path -LiteralPath $key)) {
    Write-Host "Certificate already exists: $cert"
} else {
    & $openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 825 `
        -keyout $key -out $cert `
        -subj "/CN=localhost" `
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
    if ($LASTEXITCODE -ne 0) { throw "openssl failed with code $LASTEXITCODE" }
    Write-Host "Created $cert"
}

# Trust for the current user (WebView2 reads the Windows certificate store).
& certutil.exe -user -addstore Root $cert | Out-Host
if ($LASTEXITCODE -ne 0) { throw "certutil failed with code $LASTEXITCODE" }
Write-Host "Trusted localhost certificate for the current user."
Write-Host "Restart IDOS, then sideload one of: office-addin\manifest-word.xml, manifest-excel.xml, manifest-powerpoint.xml"
