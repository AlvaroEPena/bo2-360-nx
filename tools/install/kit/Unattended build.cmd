@echo off
rem Builds bo2-360-nx for Windows without questions, for a launcher or a script: it reads no input and never waits
rem for a key. Give it the folder with your game files:
rem     "Unattended build.cmd" --game-files "D:\my dumps\Black Ops II"
rem It fetches the tools that are missing into the tools folder next to this file, builds, and writes
rem build\recomp.json. Options and exit codes: source\docs\unattended.md.
rem
rem It runs with a Python 3.11 or later that is installed. Without one it downloads Python's embeddable package from
rem python.org into tools\, checks its SHA-256 and uses that. The version and checksum below are the "python" entry
rem of source\tools\install\bootstrap_tools.py: change both places together.
setlocal
set "KIT=%~dp0"
set "PYVER=3.14.11"
set "PYSHA=52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
set "PYDIR=%KIT%tools\python-%PYVER%"
set "PYZIP=%KIT%tools\downloads\python-%PYVER%-embed-amd64.zip"

set "PY="
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul <nul && set "PY=python"
if not defined PY py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul <nul && set "PY=py -3"
if defined PY goto run
if exist "%PYDIR%\python.exe" goto portable

echo ^>^> python: downloading Python %PYVER% into "%PYDIR%"
if not exist "%KIT%tools\downloads" mkdir "%KIT%tools\downloads"
curl.exe -fsSL --retry 3 -o "%PYZIP%" "https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-embed-amd64.zip" <nul
if errorlevel 1 goto failed
certutil -hashfile "%PYZIP%" SHA256 | findstr /i /c:"%PYSHA%" >nul
if errorlevel 1 goto failed
if exist "%PYDIR%.partial" rmdir /s /q "%PYDIR%.partial"
mkdir "%PYDIR%.partial"
tar.exe -xf "%PYZIP%" -C "%PYDIR%.partial" <nul
if errorlevel 1 goto failed
ren "%PYDIR%.partial" "python-%PYVER%"
if errorlevel 1 goto failed
del "%PYZIP%"

:portable
set PY="%PYDIR%\python.exe"

:run
%PY% "%KIT%unattended.py" %* <nul
exit /b %errorlevel%

:failed
if exist "%PYZIP%" del "%PYZIP%"
echo ^>^> result: error 21 tool-download-failed: Python %PYVER% could not be downloaded, checked or unpacked
exit /b 21
