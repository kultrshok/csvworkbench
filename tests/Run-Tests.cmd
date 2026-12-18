@echo off
rem Runs the automated checks. The app test opens a window off-screen and closes it by itself.
set "PYRUN=python"
where py >nul 2>nul && set "PYRUN=py -3"
if exist "%~dp0..\runtime\python.exe" set "PYRUN="%~dp0..\runtime\python.exe" -s"
%PYRUN% "%~dp0test_engine.py"
%PYRUN% "%~dp0test_blend.py"
%PYRUN% "%~dp0test_gui.py"
pause
