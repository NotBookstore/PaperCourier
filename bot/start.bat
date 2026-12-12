@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" run.py
) else (
  echo 尚未安装依赖，请先在仓库根目录运行 scripts\install.ps1
  pause
)
