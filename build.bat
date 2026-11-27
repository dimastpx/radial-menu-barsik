@echo off
cd /d "%~dp0"
echo === Installing dependencies ===
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
%PY% -m pip install --upgrade pip
%PY% -m pip install PySide6 pyinstaller
if errorlevel 1 goto fail
set ICONARGS=
if exist icon.ico set ICONARGS=--icon icon.ico --add-data "icon.ico;."
echo.
echo === Building RadialMenu.exe ===
%PY% -m PyInstaller --noconfirm --onefile --windowed --name RadialMenu %ICONARGS% radial_menu.py
if errorlevel 1 goto fail
echo.
echo DONE: dist\RadialMenu.exe
pause
exit /b 0
:fail
echo.
echo BUILD FAILED. Check that Python is installed and added to PATH.
pause
exit /b 1
