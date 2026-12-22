@echo off
py -3.14 -I -B "%~dp0desk.py" %*
exit /b %errorlevel%
