"""Global kısayollar: Windows RegisterHotKey.

Klavye kancası (hook) kullanılmaz; bu yüzden oyunlarda tuş gecikmesi yaratmaz ve
antivirüslerce keylogger sanılmaz.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable, Dict

_MODS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
_NOREPEAT = 0x4000
_WM_HOTKEY, _WM_QUIT = 0x0312, 0x0012


def parse(combo: str) -> tuple[int, int]:
    mods, key = 0, 0
    for part in combo.lower().replace(" ", "").split("+"):
        if part in _MODS:
            mods |= _MODS[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():
            key = ord(part.upper())
        elif part[:1] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            key = 0x6F + int(part[1:])
        else:
            raise ValueError(combo)
    if not key:
        raise ValueError(combo)
    return mods, key


class HotkeyService:
    def __init__(self, bindings: Dict[str, Callable[[], None]], on_failed: Callable[[list[str]], None]):
        self._bindings = {str(combo): fn for combo, fn in bindings.items() if combo}  # ayarda null/boş: kısayol kapalı
        self._on_failed = on_failed
        self._tid = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkeys")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._ready.wait(1):
            ctypes.windll.user32.PostThreadMessageW(self._tid, _WM_QUIT, 0, 0)
            self._thread.join(timeout=1)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # mesaj kuyruğunu oluştur
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        handlers, failed = {}, []
        for i, (combo, handler) in enumerate(self._bindings.items(), 1):
            try:
                mods, key = parse(combo)
                if not user32.RegisterHotKey(None, i, mods | _NOREPEAT, key):
                    raise OSError(combo)
                handlers[i] = handler
            except (ValueError, OSError):
                failed.append(combo)
        self._ready.set()
        if failed:
            self._on_failed(failed)
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == _WM_HOTKEY and msg.wParam in handlers:
                handlers[msg.wParam]()
        for i in handlers:
            user32.UnregisterHotKey(None, i)
