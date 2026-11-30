@echo off
setlocal
cd /d "%~dp0"
python "%~dp0Falken.py" %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
