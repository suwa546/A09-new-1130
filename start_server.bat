@echo off
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] backend\.venv not found. Run the setup steps first.
  pause
  exit /b 1
)
start "" /min cmd /c "ping -n 5 127.0.0.1 >nul && start http://127.0.0.1:8000/ && start http://127.0.0.1:8000/seller/"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips="*"
pause
