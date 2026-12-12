@echo off
rem 把 bot\ 里的干净代码同步到 bot-live\（保留 .env、data、.venv）。
cd /d "%~dp0.."

robocopy bot bot-live /E /PURGE /XD .venv data __pycache__ .pytest_cache /XF .env /NFL /NDL /NJH /NJS
if errorlevel 8 (
  echo 同步失败，请检查 robocopy 输出。
  exit /b 1
)
echo.
echo 已同步 bot\ -^> bot-live\（.env、data、.venv 未改动）
echo 重启生产副本：cd bot-live ^&^& .venv\Scripts\python.exe run.py
