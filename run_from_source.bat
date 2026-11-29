@echo off
REM Runs Front Wing Designer straight from the .py files (no EXE build needed).
REM Needs Python with numpy + matplotlib (Anaconda already has both).
cd /d "%~dp0"
set "PYEXE="
for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PYEXE set "PYEXE=%%P"
for %%P in ("%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\miniconda3\python.exe" "%ProgramData%\anaconda3\python.exe") do if not defined PYEXE if exist %%P set "PYEXE=%%~P"
if not defined PYEXE set "PYEXE=python"
"%PYEXE%" -c "import numpy, matplotlib" 2>nul || "%PYEXE%" -m pip install numpy matplotlib
"%PYEXE%" wing_designer.py
if errorlevel 1 pause
