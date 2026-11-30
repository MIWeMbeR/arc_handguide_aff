@echo off
chcp 65001 >nul
set "DIR=%~dp0"
set "PY=%DIR%python\pythonw.exe"
if exist "%PY%" goto run
set "PY="
for %%X in (pythonw.exe) do if not defined PY if not "%%~$PATH:X"=="" set "PY=%%~$PATH:X"
if defined PY goto run
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
if exist "%PY%" goto run
echo [x] Python not found. Install Python 3 and enable "Add python.exe to PATH".
pause
exit /b 1
:run
start "" "%PY%" "%DIR%chart_editor.py" %*
