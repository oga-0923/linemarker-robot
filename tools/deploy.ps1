# Pico W へ LineMarker のファイルを転送する（Windows PowerShell）
#   事前準備: python -m pip install mpremote
#   使い方  : PowerShell で LineMarker フォルダを開き  .\tools\deploy.ps1
#             COMポートを指定する場合 .\tools\deploy.ps1 -Port COM5
#   ※ Thonny を開いたままだとポートが使えないので、Thonny は閉じておく
param([string]$Port = "")

Set-Location (Split-Path $PSScriptRoot -Parent)
$conn = @()
if ($Port -ne "") { $conn = @("connect", $Port) }

$files = @("config.py", "config_check.py", "compat.py", "app.py", "drive_logic.py",
           "motor.py", "servo.py", "safety.py", "web_server.py", "wifi_manager.py",
           "main.py")
$web = @("index.html", "style.css", "controller.js")

Write-Host "Pico W にファイルを転送します..."
python -m mpremote @conn fs mkdir :web 2>$null   # 既にあればエラーになるが問題なし
foreach ($f in $files) {
    python -m mpremote @conn fs cp $f ":$f"
    if ($LASTEXITCODE -ne 0) { Write-Host "転送失敗: $f" -ForegroundColor Red; exit 1 }
}
foreach ($f in $web) {
    python -m mpremote @conn fs cp "web/$f" ":web/$f"
    if ($LASTEXITCODE -ne 0) { Write-Host "転送失敗: web/$f" -ForegroundColor Red; exit 1 }
}
Write-Host "転送完了。Pico W をリセットします（接続先URLは Thonny のシェルで確認）"
python -m mpremote @conn reset
