@REM JobRadar tracker — reachable at http://localhost:8501
@echo off
set PYTHONIOENCODING=utf-8
set PLAYWRIGHT_BROWSERS_PATH=C:\JobRadar\autofill\playwright-browsers
cd /d C:\JobRadar
python -m playwright install chromium 2>nul
streamlit run tracker_app.py --server.address 0.0.0.0 --server.port 8501
