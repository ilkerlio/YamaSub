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
.venv\Scripts\python -m pip install pyinstaller || (pause & exit /b 1)
.venv\Scripts\pyinstaller --noconfirm --windowed --name AltyaziAsistani --collect-data faster_whisper --add-data altyazi/fontlar:altyazi/fontlar --add-data altyazi/modeller:altyazi/modeller --collect-all imageio_ffmpeg --collect-all janome --collect-submodules keyring.backends --copy-metadata keyring main.py || (pause & exit /b 1)
echo.
echo Hazir: dist\AltyaziAsistani\AltyaziAsistani.exe
pause
