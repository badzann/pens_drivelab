@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto :fail
)
if not exist ".venv\d2.ready" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :fail
  type nul > ".venv\d2.ready"
)
".venv\Scripts\python.exe" app\dashboard.py
if errorlevel 1 goto :fail
exit /b 0
:fail
echo Periksa pesan di atas dan panduan README.md.
pause
exit /b 1
