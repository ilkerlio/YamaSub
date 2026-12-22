@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Ilk kurulum yapiliyor, birkac dakika surebilir...
  py -3 -m venv .venv || (echo Python bulunamadi. python.org adresinden Python 3.12 kur. & pause & exit /b 1)
)
fc /b requirements.txt .venv\kuruldu.txt >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python -m pip install -r requirements.txt || (echo Kurulum basarisiz oldu. & pause & exit /b 1)
  copy /y requirements.txt .venv\kuruldu.txt >nul
)
.venv\Scripts\python main.py
if errorlevel 1 pause
