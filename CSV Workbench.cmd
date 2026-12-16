@echo off
rem Starts CSV Workbench. Drop CSV files onto this launcher to import them straight away.
rem The first run installs the Python packages; later runs skip that.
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
