@echo off
rem JeaxLive'i kaynak koddan baslatir. Python 3.10+ gerekir; bagimliliklar ilk acilista kurulur.
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python bulunamadi. https://python.org/downloads adresinden "Add to PATH" secenegiyle kurun.
  pause
  exit /b 1
)
python -c "import faster_whisper, sentencepiece, soundcard, psutil" >nul 2>nul
if errorlevel 1 (
  echo Ilk kurulum: bagimliliklar yukleniyor...
  python -m pip install --user -r requirements.txt
  if errorlevel 1 ( echo Bagimliliklar kurulamadi. & pause & exit /b 1 )
)
start "" pythonw -m jeaxlive.app
