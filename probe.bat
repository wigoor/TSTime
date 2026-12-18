@echo off
rem Opens Flex, lists the rows for a day and saves an HTML dump + screenshot.
rem Usage: probe.bat [YYYY-MM-DD]
cd /d "%~dp0"
if "%~1"=="" (.venv\Scripts\python -m tstime.flex probe) else (.venv\Scripts\python -m tstime.flex probe --date %1)
pause
