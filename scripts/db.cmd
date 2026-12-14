@echo off
rem Database tasks for schema governance. Reads SUPABASE_DB_URL from .env. Usage:
rem   scripts\db.cmd inspect            read-only inventory
rem   scripts\db.cmd migrate [--apply]  dry run, or apply pending migrations
rem   scripts\db.cmd load [--replace]   load ETL output
rem   scripts\db.cmd verify             counts, RLS and role checks
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.db %*
exit /b %ERRORLEVEL%
