@echo off
rem HTML governance dashboard (read-only, gov_reader). Opens http://127.0.0.1:8502
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m dashboard.web %*
