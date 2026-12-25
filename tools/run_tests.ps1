# PC上の自動テストをすべて実行する（Windows PowerShell）
#   使い方: LineMarker フォルダで  .\tools\run_tests.ps1
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONIOENCODING = "utf-8"
$ok = $true

Write-Host "== Python（走行ロジック・安全監視・サーボ・設定・通信の結合テスト） =="
Push-Location tests
python -m unittest discover -p "test_*.py"
if ($LASTEXITCODE -ne 0) { $ok = $false }
Pop-Location

Write-Host "== JavaScript（操作画面の入力判定・マルチタッチ） =="
node tests/controller.test.js
if ($LASTEXITCODE -ne 0) { $ok = $false }

if ($ok) { Write-Host "すべて成功" -ForegroundColor Green } else { Write-Host "失敗あり" -ForegroundColor Red; exit 1 }
