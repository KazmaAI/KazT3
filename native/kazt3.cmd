@echo off
rem KazT3 launcher. No arguments: open the window. Anything else goes to the helper (kaz.py).
rem minimum.py is the one place that says which Python is new enough.
setlocal DisableDelayedExpansion
set "HERE=%~dp0"
set "PY="
set "PYW="
set "OLD="

where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -I "%HERE%minimum.py" >nul 2>nul
if errorlevel 1 goto py_is_old
set "PY=py -3"
where pyw >nul 2>nul
if not errorlevel 1 set "PYW=pyw -3"
goto found

:py_is_old
py -3 -I -c "pass" >nul 2>nul
if not errorlevel 1 set "OLD=py -3"

:try_python
python -I "%HERE%minimum.py" >nul 2>nul
if errorlevel 1 goto python_is_old
set "PY=python"
where pythonw >nul 2>nul
if not errorlevel 1 set "PYW=pythonw"
goto found

:python_is_old
python -I -c "pass" >nul 2>nul
if not errorlevel 1 set "OLD=python"

rem A program that starts this file can hand it a short PATH. Python's own launcher is then still in one of two places.
call :try_place "%LOCALAPPDATA%\Programs\Python\Launcher"
if defined PY goto found
call :try_place "%SystemRoot%"
if defined PY goto found
goto no_python

:try_place
if not exist "%~1\py.exe" exit /b 0
"%~1\py.exe" -3 -I "%HERE%minimum.py" >nul 2>nul
if errorlevel 1 exit /b 0
set PY="%~1\py.exe" -3
if exist "%~1\pyw.exe" set PYW="%~1\pyw.exe" -3
exit /b 0

:found
if "%~1"=="" goto window
%PY% -X utf8 -I -B "%HERE%kaz.py" %*
exit /b %ERRORLEVEL%

:window
%PY% -I -c "import tkinter" >nul 2>nul
if errorlevel 1 goto no_tk
if not defined PYW goto console_window
start "" %PYW% -I -B "%HERE%panel.py"
exit /b 0

:console_window
%PY% -I -B "%HERE%panel.py"
exit /b %ERRORLEVEL%

:no_python
if not defined OLD goto none_at_all
%OLD% -I "%HERE%minimum.py"
goto how_to_get_it

:none_at_all
echo KazT3 needs Python, and none was found.

:how_to_get_it
echo Install the newest Python from https://www.python.org/downloads/ and keep "py launcher" ticked,
echo then start KazT3 again.
if "%~1"=="" pause
exit /b 1

:no_tk
echo This Python cannot open windows: the "tcl/tk" part is missing.
echo Run the Python installer again, choose Modify, tick "tcl/tk and IDLE", then start KazT3 again.
pause
exit /b 1
