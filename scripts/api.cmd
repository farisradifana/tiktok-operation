@echo off
rem Governance API for the n8n agents (fictional simulation). Binds API_HOST:API_PORT from .env (default 127.0.0.1:8800).
rem Needs GOV_API_KEY, GOV_REVIEWER_KEY and SUPABASE_DB_AGENT_URL in .env. Stop with Ctrl+C.
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.api %*
exit /b %ERRORLEVEL%
