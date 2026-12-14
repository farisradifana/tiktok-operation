@echo off
rem Run the ETL: raw-data\ -> data\ (good-data, rejected, duplicates, quarantine, logs, DQ report).
rem Extra args are passed through, e.g. --force --as-of 2026-12-12
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.etl %*
exit /b %ERRORLEVEL%
