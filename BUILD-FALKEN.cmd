@echo off
setlocal
cd /d "%~dp0"
python "%~dp0Falken.py" --build-only %*
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
