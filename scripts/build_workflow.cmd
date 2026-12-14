@echo off
rem Rebuild n8n\tiktok-governance-intelligence.workflow.json from the original workflow (which is only read).
rem Also writes docs\N8N_ADDED_NODES.md. Does not import or activate anything in n8n.
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.n8n_build.build %*
exit /b %ERRORLEVEL%
