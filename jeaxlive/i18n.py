"""Arayüz metinleri. locales/tr.txt anahtar listesidir; diğer dosyaların aynı satırı onun çevirisidir."""
from __future__ import annotations

import ctypes
import locale
import sys
from pathlib import Path

DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "locales"
_table: dict[str, str] = {}


def load(code: str) -> dict[str, str]:
    keys, values = ((DIR / f"{c}.txt").read_text(encoding="utf-8").splitlines() for c in ("tr", code))
    if code == "ar":  # sağdan sola işareti: cümle sonundaki nokta doğru uçta dursun
        values = [v + "\u200f" for v in values]
    return dict(zip(keys, values))


def system_language() -> str:
    """Windows'un dili ('tr', 'en', ...)."""
    code = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "en_US")[:2]
    return "no" if code in ("nb", "nn") else code  # Norveççe: Windows "nb"/"nn", altyazı listesi "no" der


def language_name(code: str) -> str:
    """Dilin Windows dilindeki adı ('ja' -> 'Japonca')."""
    buf = ctypes.create_unicode_buffer(80)
    ctypes.windll.kernel32.GetLocaleInfoEx(code, 0x6F, buf, 80)  # LOCALE_SLOCALIZEDLANGUAGENAME
    return buf.value


def set_language(code: str) -> None:
    global _table
    if code == "auto":
        code = system_language()
    _table = load(code if (DIR / f"{code}.txt").exists() else "en")


def _(text: str, *args) -> str:
    out = _table.get(text, text)
    return out.format(*args) if args else out
