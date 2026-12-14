@echo off
rem Risk scoring and ML (fictional simulation). Usage:
rem   scripts\risk.cmd train     features, rule score, models, evaluation, model card (local only)
rem   scripts\risk.cmd publish   write scores and models to Postgres (reads SUPABASE_DB_URL from .env)
rem   scripts\risk.cmd status    show the last evaluation
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.risk %*
exit /b %ERRORLEVEL%
