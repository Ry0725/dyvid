# 本地打一个 Windows 发布包（dist\dyvid-windows-x64.zip）
# 用法：powershell -ExecutionPolicy Bypass -File pack.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$py = "..\pw-venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "== 安装依赖 =="
& $py -m pip install -q -r requirements.txt
& $py -m pip install -q pyinstaller

Write-Host "== PyInstaller 打包 =="
& $py -m PyInstaller --noconfirm --clean dyvid.spec

Write-Host "== 压缩 =="
$dist = Join-Path $root "dist\dyvid"
Remove-Item (Join-Path $dist "data") -Recurse -Force -ErrorAction SilentlyContinue
$zip = Join-Path $root "dist\dyvid-windows-x64.zip"
Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $dist "*") -DestinationPath $zip -CompressionLevel Optimal

$mb = [math]::Round((Get-Item $zip).Length / 1MB)
Write-Host "完成：dist\dyvid-windows-x64.zip（$mb MB）"
