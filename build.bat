@echo off
rem JeaxLiveSubtitles uygulamasini ve tek dosyalik kurulum EXE'sini derler.
rem Temiz bir sanal ortam kullanir; bilgisayardaki diger Python paketleri EXE'ye karismaz.
setlocal
cd /d "%~dp0"
if not defined VENV set "VENV=%~dp0.venv-build"
set "PY=%VENV%\Scripts\python.exe"

if not exist "%PY%" (
  echo [0/4] Derleme ortami hazirlaniyor...
  python -m venv "%VENV%" || goto :fail
)
"%PY%" -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller || goto :fail
rem faster-whisper duz onnxruntime kurar ve DirectML surumunun dosyalarini ezer; dogru olani en son kurulur.
"%PY%" -c "import onnxruntime as o; assert 'DmlExecutionProvider' in o.get_available_providers()" 2>nul || (
  "%PY%" -m pip uninstall -q -y onnxruntime onnxruntime-directml
  "%PY%" -m pip install -q --disable-pip-version-check onnxruntime-directml || goto :fail
)

echo [1/4] Testler...
"%PY%" -X utf8 tests\test_core.py || goto :fail

echo [2/4] Uygulama derleniyor...
"%PY%" setup\version_info.py || goto :fail
"%PY%" -m PyInstaller --noconfirm --log-level WARN JeaxLive.spec || goto :fail

echo [3/4] Kurulum paketi hazirlaniyor...
"%PY%" -c "import shutil; shutil.make_archive('build/payload', 'zip', 'dist/JeaxLiveSubtitles')" || goto :fail

echo [4/4] Kurulum EXE'si derleniyor...
"%PY%" -m PyInstaller --noconfirm --log-level WARN --onefile --windowed --name JeaxLiveSubtitles-Setup ^
  --icon "%~dp0assets\icon.ico" --add-data "%~dp0assets\icon.ico;." --add-data "%~dp0build\payload.zip;." ^
  --add-data "%~dp0locales;locales" --paths "%~dp0." ^
  --version-file "%~dp0build\version-setup.txt" --specpath build --distpath dist_setup setup\setup_wizard.py || goto :fail

echo.
echo Hazir: dist_setup\JeaxLiveSubtitles-Setup.exe  (dagitilacak tek dosya)
echo        dist\JeaxLiveSubtitles\JeaxLiveSubtitles.exe     (kurulumsuz klasor)
exit /b 0

:fail
echo.
echo DERLEME BASARISIZ
exit /b 1
