@echo off
rem First-time setup: creates .venv and installs TSTime.
cd /d "%~dp0"
py -3 -m venv .venv || goto :err
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -e . || goto :err
echo.
echo Done. Start TSTime with run.bat
pause
exit /b 0
:err
echo Setup failed. Is Python 3.10+ installed (python.org, tick "Add to PATH")?
pause
exit /b 1
