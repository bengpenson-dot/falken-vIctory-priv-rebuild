@echo off
setlocal
cd /d "%~dp0"
python "%~dp0Falken.py" --validate %*
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
