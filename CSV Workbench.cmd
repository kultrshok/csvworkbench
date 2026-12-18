@echo off
rem Starts CSV Workbench. Drop CSV files onto this launcher to import them straight away.
rem The bundled build carries its own Python in runtime\: nothing to install, no admin rights, no internet.
if exist "%~dp0runtime\pythonw.exe" (
	start "" "%~dp0runtime\pythonw.exe" -E -s "%~dp0tools\csv_workbench.py" %*
	exit /b 0
)
rem From a source checkout: the first run installs the Python packages from the wheels folder; later runs skip that.
rem Fully offline: Python 3.12 or newer must already be installed, and pip may only use the wheels folder.
set "PYOK="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && set "PYOK=1"
if not defined PYOK python -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>nul && set "PYOK=1"
if not defined PYOK (
	echo Python 3.12 or newer isn't installed. Install it for your user, then run this again. Nothing is downloaded.
	pause
	exit /b 1
)
set "PIP_NO_INDEX=1"
set "PIP_FIND_LINKS=%~dp0wheels"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Setup-Python.ps1" -ProjectDir "%~dp0." -MinVersion 3.12
if errorlevel 1 (
	pause
	exit /b 1
)
where pyw >nul 2>nul
if not errorlevel 1 (
	start "" pyw -3 "%~dp0tools\csv_workbench.py" %*
	exit /b 0
)
where pythonw >nul 2>nul
if not errorlevel 1 (
	start "" pythonw "%~dp0tools\csv_workbench.py" %*
	exit /b 0
)
echo Couldn't find pythonw. Read the messages above.
pause
