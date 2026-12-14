@echo off
rem Phase 8 integration checks: n8n audit rows, human review, Governance API (read-only).
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.integration.check %*
exit /b %ERRORLEVEL%
