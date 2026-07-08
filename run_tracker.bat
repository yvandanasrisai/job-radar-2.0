@echo off
set PYTHONIOENCODING=utf-8
cd /d C:\JobRadar
streamlit run tracker_app.py --server.address 0.0.0.0 --server.port 8501
