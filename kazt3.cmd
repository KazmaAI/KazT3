@echo off
if "%~1"=="" (
    py -3.14 -I -B "%~dp0desk.py" gui
    exit /b
)
py -3.14 -I -B "%~dp0desk.py" %*
exit /b %errorlevel%
