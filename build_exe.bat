@echo off
REM ============================================================
REM  Front Wing Designer - builds FrontWingDesigner.exe
REM  Double-click this file. Needs Python 3.9+ (Anaconda is fine).
REM  First run downloads ~100 MB of packages and takes 2-5 min.
REM ============================================================
setlocal
cd /d "%~dp0"
title Front Wing Designer - building EXE
set "PYEXE="

REM 1) Python launcher
for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do (
    if not defined PYEXE set "PYEXE=%%P"
)
REM 2) Anaconda / Miniconda default locations
for %%P in ("%USERPROFILE%\anaconda3\python.exe" "%USERPROFILE%\miniconda3\python.exe" "%LOCALAPPDATA%\anaconda3\python.exe" "%ProgramData%\anaconda3\python.exe" "%ProgramData%\Anaconda3\python.exe") do (
    if not defined PYEXE if exist %%P set "PYEXE=%%~P"
)
REM 3) python on PATH (skips the Microsoft Store stub)
if not defined PYEXE (
    for /f "delims=" %%P in ('where python 2^>nul') do (
        if not defined PYEXE (
            "%%P" -c "import tkinter" >nul 2>nul && set "PYEXE=%%P"
        )
    )
)
if not defined PYEXE (
    echo.
    echo  Could not find Python. Install it from https://www.python.org/downloads/
    echo  ^(tick "Add python.exe to PATH"^) or run this from the Anaconda Prompt.
    pause
    exit /b 1
)
echo Using Python: %PYEXE%
"%PYEXE%" -c "import tkinter" || (echo This Python has no tkinter - use python.org or Anaconda Python & pause & exit /b 1)

if not exist ".build_venv\Scripts\python.exe" (
    echo Creating build environment...
    "%PYEXE%" -m venv .build_venv || goto :fail
)
set "VPY=.build_venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip >nul
echo Installing numpy, matplotlib, pillow, pyinstaller...
"%VPY%" -m pip install numpy matplotlib pillow pyinstaller tkinterdnd2 || goto :fail

echo Building FrontWingDesigner.exe ...
"%VPY%" -m PyInstaller --noconfirm --onefile --windowed --name FrontWingDesigner ^
    --hidden-import mpl_toolkits.mplot3d --hidden-import PIL._tkinter_finder ^
    --collect-all tkinterdnd2 --add-data "docs\USER_GUIDE.md;docs" --add-data "docs\guide;docs\guide" ^
    --icon assets\icon.ico wing_designer.py || goto :fail

copy /y "dist\FrontWingDesigner.exe" "FrontWingDesigner.exe" >nul
echo.
echo  ===========================================================
echo   DONE:  %CD%\FrontWingDesigner.exe
echo  ===========================================================
pause
exit /b 0

:fail
echo.
echo  Build failed - scroll up for the error.
echo  Fallback: open "Anaconda Prompt", cd to this folder and run
echo     pip install pyinstaller
echo     pyinstaller --onefile --windowed --name FrontWingDesigner --hidden-import mpl_toolkits.mplot3d --hidden-import PIL._tkinter_finder --collect-all tkinterdnd2 --icon assets\icon.ico wing_designer.py
pause
exit /b 1
