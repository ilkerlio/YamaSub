@echo off
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
if not exist .venv\Scripts\python.exe (echo Once calistir.bat dosyasini ac. & pause & exit /b 1)
set /p AD=Anime adi: 
.venv\Scripts\python main.py --forum "%AD%"
pause
