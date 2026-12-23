# -*- mode: python ; coding: utf-8 -*-
# Klasör (onedir) derlemesi: her açılışta geçici klasöre açılmaz, bu yüzden hızlı başlar.
# faster_whisper (VAD modeli) ve soundcard (.h dosyaları) veri dosyaları olmadan çalışmaz.
from PyInstaller.utils.hooks import collect_data_files

a = Analysis(
    ['jeaxlive_main.py'],
    datas=[('config.json', '.'), ('languages.json', '.'), ('assets/icon.ico', 'assets'), ('locales', 'locales')]
          + collect_data_files('faster_whisper') + collect_data_files('soundcard'),
    hiddenimports=['soundcard', 'faster_whisper', 'sentencepiece', 'ctranslate2'],
    excludes=['hf_xet', 'torch', 'torchvision', 'transformers', 'scipy', 'pandas', 'matplotlib', 'sklearn', 'PIL', 'IPython', 'pytest'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='JeaxLiveSubtitles', console=False, upx=False, version='build/version.txt', icon='assets/icon.ico')
coll = COLLECT(exe, a.binaries, a.datas, name='JeaxLiveSubtitles', upx=False)
