@echo off
rem Governance dashboard (read-only, gov_reader). Opens http://127.0.0.1:8501
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m streamlit run dashboard\app.py %*
