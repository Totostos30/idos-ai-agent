# Запуск Эйдоса: сервер речи (если есть) + оболочка Tauri (она сама запускает Python-ядро).
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:IDOS_ROOT = $Root
if (-not (Test-Path ".venv\Scripts\python.exe")) { Write-Host "Сначала запустите scripts\Setup.ps1" -ForegroundColor Yellow; exit 1 }
$stt = Join-Path $Root "tools\gigastt\bin\gigastt.exe"
$busy = @(Get-NetTCPConnection -State Listen -LocalPort 9876 -ErrorAction SilentlyContinue).Count -gt 0
if ((Test-Path $stt) -and -not $busy) {
  # GigaSTT — консольное приложение и пишет tracing-логи в stdout/stderr. Запускаем
  # обёртку полностью скрытой и уводим оба потока в logs, иначе при старте появляется
  # второе окно PowerShell с этими логами. Start-STT.ps1 остаётся для ручного запуска.
  $logDir = Join-Path $Root "logs"
  New-Item -ItemType Directory -Force $logDir | Out-Null
  Start-Process powershell.exe -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "gigastt.out.log") `
    -RedirectStandardError (Join-Path $logDir "gigastt.err.log") `
    -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $PSScriptRoot "Start-STT.ps1")
}
if ($args -contains "--release" -and (Test-Path "src-tauri\target\release\idos.exe")) { & "src-tauri\target\release\idos.exe"; exit }
npm run tauri dev
