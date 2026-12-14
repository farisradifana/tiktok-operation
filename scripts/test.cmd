@echo off
rem Run the test suite with the project virtual environment. Extra args go to pytest.
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m pytest %*
exit /b %ERRORLEVEL%
