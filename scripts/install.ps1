# PaperCourier Windows 安装脚本：创建 bot\.venv、安装依赖、生成 bot\.env。
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$App = Join-Path $Root "bot"
Set-Location $App

$Python = "python"
if (Get-Command py -ErrorAction SilentlyContinue) { $Python = "py" }

& $Python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw "需要 Python 3.11+，请从 https://www.python.org/downloads/ 安装。"
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "创建虚拟环境 bot\.venv ..."
    & $Python -m venv .venv
}

Write-Host "安装 Python 依赖 ..."
& .\.venv\Scripts\python.exe -m pip install -q -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "已生成 bot\.env，请填写 QQ_APP_ID 和 QQ_APP_SECRET。"
}

Write-Host ""
Write-Host "安装完成。启动：bot\start.bat"
Write-Host "然后打开 http://127.0.0.1:8790"
Write-Host ""
Write-Host "注意：Windows 本身没有 lp/lpstat，实际打印需要一台可访问的 CUPS 服务器。"
