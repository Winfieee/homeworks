@echo off
chcp 65001 >nul
rem Сборка cutup.exe на своём Windows-компьютере (нужен установленный Python 3)
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller || goto :err
python -m PyInstaller --onefile --console --name cutup --add-data "samples;samples" cutup.py || goto :err
echo.
echo Готово: %~dp0dist\cutup.exe
pause
exit /b 0
:err
echo Ошибка сборки. Проверьте, что Python установлен и есть в PATH.
pause
exit /b 1
