@echo off
rem oyer-lex launcher for Windows. Double-click to start. Close this window to stop.
rem Keep this file ASCII with CRLF line endings. Korean messages live in launch\*.txt.
rem This file only picks a Python. Checks and startup are in tools\launch_windows.py,
rem so that no environment value is ever expanded on a command line here.
rem Options: --with-archive also gets the full-text archive, --no-download never downloads.
rem Each argument is only compared. The words passed on below are fixed ones from this file.
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHONUTF8=1"
set "GET="
set "KEEP="
:nextarg
if "%~1"=="" goto argsdone
if /i "%~1"=="--with-archive" goto witharchive
if /i "%~1"=="--no-download" goto nodownload
echo Unknown option. Use --with-archive or --no-download.
goto fail
:witharchive
set "GET=--with-archive"
shift /1
goto nextarg
:nodownload
set "KEEP=--no-download"
shift /1
goto nextarg
:argsdone
cd /d "%~dp0"
if errorlevel 1 goto fail

set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto havepython
set "PY=python"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto havepython
type launch\nopython.txt
goto fail

:havepython
%PY% -B tools\launch_windows.py %GET% %KEEP%
rem "if errorlevel 1" would miss negative exit codes.
if not "%ERRORLEVEL%"=="0" goto fail
exit /b 0

:fail
echo.
pause
exit /b 1
