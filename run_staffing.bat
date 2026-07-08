@echo off
set PYTHONIOENCODING=utf-8
cd /d C:\JobRadar
python staffing_radar.py >> run_staffing.log 2>&1
