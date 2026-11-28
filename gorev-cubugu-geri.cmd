@echo off
setlocal
set "python=%~dp0.venv\Scripts\python.exe"
if not exist "%python%" (
    echo Install the Python dependencies as described in README.md first. 1>&2
    exit /b 1
)
"%python%" "%~dp0serit_v5.pyw" --restore-taskbar
exit /b %errorlevel%
