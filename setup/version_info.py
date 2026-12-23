"""EXE'lerin Özellikler > Ayrıntılar bilgisi: build/version.txt (uygulama) ve build/version-setup.txt (kurulum)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jeaxlive import __version__ as V

NAME = "JeaxLiveSubtitles"
(ROOT / "build").mkdir(exist_ok=True)
for file, exe, text in (("version.txt", NAME, "JeaxLiveSubtitles: live translated subtitles for any sound on your PC"),
                        ("version-setup.txt", NAME + "-Setup", "JeaxLiveSubtitles Setup")):
    nums = tuple(map(int, V.split("."))) + (0,)
    strings = dict(CompanyName="JeaxTech", FileDescription=text, FileVersion=V, InternalName=exe, LegalCopyright="\u00a9 2026 JeaxTech, MIT licence",
                   OriginalFilename=exe + ".exe", ProductName=NAME, ProductVersion=V)
    (ROOT / "build" / file).write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={nums}, prodvers={nums}), kids=[StringFileInfo([StringTable('040904B0', ["
        + ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
        + "])]), VarFileInfo([VarStruct('Translation', [0x409, 1200])])])\n", encoding="utf-8")
