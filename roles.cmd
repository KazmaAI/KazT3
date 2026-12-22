@echo off
py -3.14 -I -B "%~dp0trial.py" --roles %*
exit /b %errorlevel%
