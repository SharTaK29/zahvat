@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Building Zahvat.exe ...
python -m pip install --upgrade pillow pillow-lunasvg segno pyinstaller || goto :error
python -m PyInstaller --noconfirm --clean --onedir --name Zahvat --add-data "web;web" --collect-all pillow_lunasvg server.py || goto :error
rem Only the small example ships with the exe; other packs are .zip files added with «Добавить пак».
robocopy "packs\Пример" "dist\Zahvat\packs\Пример" /E >nul
echo.
echo DONE: dist\Zahvat\Zahvat.exe  (copy the whole dist\Zahvat folder)
pause
exit /b 0
:error
echo BUILD FAILED
pause
exit /b 1
