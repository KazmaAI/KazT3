@echo off
rem KazT3 launcher. No arguments: open the window. Anything else goes to the helper (kaz.py).
setlocal DisableDelayedExpansion
set "HERE=%~dp0"
set "PY="
set "PYW="

where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 goto try_python
set "PY=py -3"
where pyw >nul 2>nul
if not errorlevel 1 set "PYW=pyw -3"
goto found

:try_python
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 goto no_python
set "PY=python"
where pythonw >nul 2>nul
if not errorlevel 1 set "PYW=pythonw"

:found
if "%~1"=="" goto window
%PY% -X utf8 -I -B "%HERE%kaz.py" %*
exit /b %ERRORLEVEL%

:window
%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 goto no_tk
if not defined PYW goto console_window
start "" %PYW% -I -B "%HERE%panel.py"
exit /b 0

:console_window
%PY% -I -B "%HERE%panel.py"
exit /b %ERRORLEVEL%

:no_python
echo KazT3 needs Python 3.10 or newer, and none was found.
echo Install it from https://www.python.org/downloads/ and keep "py launcher" ticked,
echo then start KazT3 again.
pause
exit /b 1

:no_tk
echo This Python cannot open windows: the "tcl/tk" part is missing.
echo Run the Python installer again, choose Modify, tick "tcl/tk and IDLE", then start KazT3 again.
pause
exit /b 1
