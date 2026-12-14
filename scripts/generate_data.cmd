@echo off
rem Generate synthetic raw files into raw-data\ (flat). Extra args are passed through, e.g. --force --scale 0.05
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -W ignore -m src.data_generator %*
exit /b %ERRORLEVEL%
