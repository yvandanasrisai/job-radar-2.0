@echo off
REM One-time / repair setup for JobRadar autofill browser stack
set PYTHONIOENCODING=utf-8
set PLAYWRIGHT_BROWSERS_PATH=C:\JobRadar\autofill\playwright-browsers
cd /d C:\JobRadar
echo Installing Playwright Chromium to %PLAYWRIGHT_BROWSERS_PATH%...
python -m playwright install chromium
echo.
python -m autofill.doctor --test
if errorlevel 1 (
  echo SETUP FAILED - see output above
  exit /b 1
)
echo SETUP OK - autofill browser is ready
exit /b 0
