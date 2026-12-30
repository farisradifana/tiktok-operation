@echo off
rem Copy the variables the VPS needs from .env to the clipboard, to paste into Coolify. Prints names only.
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" deploy\vps_env.py
exit /b %ERRORLEVEL%
