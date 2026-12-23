"""Ekran üstü altyazı penceresi: tıklama geçirgen, odak almaz, altyazı yokken tamamen gizli.

Konum, yatay orta nokta (`cx`) + sabit kenar (`edge`, `anchor`) olarak saklanır: ekranın alt
yarısındaysa alt kenar sabittir ve uzun metin yukarı büyür, üst yarıdaysa tersi.
"""
from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes
from tkinter import font as tkfont
from typing import Callable, NamedTuple

from .widgets import YELLOW, animate

_user32 = ctypes.windll.user32
_user32.GetParent.argtypes, _user32.GetParent.restype = [wintypes.HWND], wintypes.HWND
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
_EXSTYLE = -20
_LAYERED, _TRANSPARENT, _TOOLWINDOW, _NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
_TOPMOST = wintypes.HWND(-1)
_NOSIZE_NOMOVE, _NOACTIVATE_POS = 0x1 | 0x2, 0x10
_SHOW, _HIDE = 0x40, 0x80
MIN_W, MAX_W = 300, 1800
MAX_LINES = 3  # uzun konuşma ekranı kaplamasın: üstteki satırlar kayar, son söylenen hep görünür
# stil: (üst satır, alt satır, zemin, kontur)
STYLES = {"classic": ("#ffffff", "#cfd8dc", "#000000", "#000000"), "yellow": ("#ffd65a", "#ffffff", "#000000", "#000000"),
          "light": ("#1d1a29", "#4a4466", "#f6f3ea", "#ffffff")}
_KEY = "#010101"  # arka plan kapalıyken saydamlaşan renk


class Rect(NamedTuple):
    x: int
    y: int
    w: int
    h: int


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def monitors() -> list[tuple[Rect, Rect]]:
    """(tüm alan, görev çubuğu hariç alan) listesi; ana ekran ilk sırada."""
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def visit(handle, _dc, _rect, _data):
        info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
        _user32.GetMonitorInfoW(wintypes.HMONITOR(handle), ctypes.byref(info))
        full, work = (Rect(r.left, r.top, r.right - r.left, r.bottom - r.top) for r in (info.rcMonitor, info.rcWork))
        found.insert(0 if info.dwFlags & 1 else len(found), (full, work))
        return True
    _user32.EnumDisplayMonitors(None, None, proto(visit), 0)
    return found or [(Rect(0, 0, 1280, 720),) * 2]


def monitor_at(x: float, y: float) -> tuple[Rect, Rect]:
    """Noktayı içeren, yoksa en yakın ekran (çıkarılmış ikinci monitör)."""
    def distance(m):
        r = m[0]
        return max(r.x - x, 0, x - r.x - r.w + 1) + max(r.y - y, 0, y - r.y - r.h + 1)  # sağ/alt kenar komşu ekranındır
    return min(monitors(), key=distance)


class DualSubtitleOverlay:
    def __init__(self, cfg, master, scale: float = 1.0, move_hint: str = "",
                 on_change: Callable[[], None] = lambda: None, on_done: Callable[[], None] = lambda: None):
        self.cfg, self.scale, self.move_hint = cfg, scale, move_hint
        self.on_change = on_change  # konum/genişlik/metin değişti
        self.moving = False
        self.visible = True
        self.text = ("", "")
        self._after_id = None
        self._shown = False
        self._grab = None

        self.root = tk.Toplevel(master, bg="#000000", highlightcolor=YELLOW, highlightbackground=YELLOW, highlightthickness=0)
        self.root.wm_attributes("-alpha", 0.0)
        self.root.overrideredirect(True)
        self.fonts = (tkfont.Font(), tkfont.Font())
        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.root.bind("<Motion>", lambda e: self.root.configure(
            cursor="sb_h_double_arrow" if self._on_edge(e) else "fleur"))
        self.root.bind("<Button-1>", self._press)
        self.root.bind("<B1-Motion>", self._drag)
        self.root.bind("<ButtonRelease-1>", lambda e: self._commit())
        self.root.bind("<Double-Button-1>", lambda e: on_done())

        self.root.update_idletasks()
        self._hwnd = _user32.GetParent(self.root.winfo_id())
        try:  # Windows 11: yuvarlak köşe; eski sürümler yok sayar
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(self._hwnd), 33, ctypes.byref(ctypes.c_int(2)), 4)
        except (AttributeError, OSError):
            pass
        self._set_exstyle()
        self._show(False)
        self.apply_style()

    # ---------- pencere ----------
    def _set_exstyle(self) -> None:
        style = _user32.GetWindowLongW(self._hwnd, _EXSTYLE) | _LAYERED | _TOOLWINDOW | _NOACTIVATE
        style = style & ~_TRANSPARENT if self.moving else style | _TRANSPARENT
        _user32.SetWindowLongW(self._hwnd, _EXSTYLE, style)

    def _show(self, on: bool, r: Rect | None = None) -> None:
        """Gizliyken pencere masaüstü birleştiricisinden tamamen çıkar: oyun/video FPS'ini etkilemez."""
        appearing = on and not self._shown
        self._shown = on
        opacity = self.opacity()
        if appearing:
            self.root.wm_attributes("-alpha", 0.0)
        # Konum burada açıkça verilir: aksi hâlde bu çağrı Tk'nin bekleyen geometry() isteğini (0,0) ile ezer.
        _user32.SetWindowPos(self._hwnd, _TOPMOST, *(r or (0, 0, 0, 0)),
                             (0 if r else _NOSIZE_NOMOVE) | _NOACTIVATE_POS | (_SHOW if on else _HIDE))
        if appearing:
            animate(self.root, 140, lambda t: self.root.wm_attributes("-alpha", opacity * t))

    # ---------- konum ----------
    def width(self) -> int:
        return int(max(MIN_W, self.cfg.get("overlay.width", 780)) * self.scale)

    def rect(self, h: int) -> Rect:
        """`h` yüksekliğinde bir kutunun ekrandaki yeri; her zaman bir monitörün içinde kalır."""
        cx, edge, bottom = self.cfg.get("overlay.cx"), self.cfg.get("overlay.edge"), self.cfg.get("overlay.anchor") != "top"
        if cx is None or edge is None:
            work = monitors()[0][1]
            cx, edge, bottom = work.x + work.w // 2, work.y + work.h - int(40 * self.scale), True
        full = monitor_at(cx, edge)[0]
        w = min(self.width(), full.w)
        x = max(full.x, min(int(cx) - w // 2, full.x + full.w - w))
        y = max(full.y, min(int(edge) - (h if bottom else 0), full.y + full.h - h))
        return Rect(x, y, w, h)

    def _store(self, cx: float, edge: float, anchor: str) -> None:
        self.cfg.update({"overlay.cx": int(cx), "overlay.edge": int(edge), "overlay.anchor": anchor})
        self.refresh()

    def move_to(self, x: float, y: float, h: int) -> None:
        """Kutunun sol üst köşesini taşır (kaydetmez; bırakınca `_commit`). Ekran ortasına yapışır."""
        cx, cy = x + self.width() / 2, y + h / 2
        full = monitor_at(cx, cy)[0]
        if abs(cx - (full.x + full.w / 2)) < 14 * self.scale:
            cx = full.x + full.w / 2
        bottom = cy > full.y + full.h / 2
        # Kenar bu ekranda kalsın: alt alta dizili ekranlarda taşan kenar kutuyu komşu ekrana atlatıyordu.
        self._store(cx, min(y + h, full.y + full.h - 1) if bottom else max(y, full.y), "bottom" if bottom else "top")

    def resize_to(self, half_width: float) -> None:
        """Ortası sabit kalarak genişlet/daralt."""
        self.cfg.update({"overlay.width": int(max(MIN_W, min(MAX_W, 2 * half_width / self.scale)))})
        self.refresh()

    def preset(self, where: str) -> None:
        r = self.rect(1)
        work = monitor_at(r.x + r.w / 2, r.y)[1]
        gap, cx = int(40 * self.scale), work.x + work.w / 2
        if where == "middle":
            h = self.root.winfo_reqheight()
            self._store(cx, work.y + (work.h + h) / 2, "bottom")
        else:
            self._store(cx, work.y + gap if where == "top" else work.y + work.h - gap, where)
        self.commit()

    def commit(self) -> None:
        self.cfg.save_user()

    def reset_position(self) -> None:
        self.cfg.save_user(**{"overlay.cx": None, "overlay.edge": None, "overlay.anchor": "bottom"})
        self.refresh()

    # ---------- ekranda sürükleme ----------
    def _on_edge(self, e) -> bool:
        x = e.x_root - self.root.winfo_rootx()
        return min(x, self.root.winfo_width() - x) < 18 * self.scale

    def _press(self, e) -> None:
        r = self.rect(self.root.winfo_height())
        self._grab = ("width", r.x + r.w / 2) if self._on_edge(e) else ("move", e.x_root - r.x, e.y_root - r.y)

    def _drag(self, e) -> None:
        if not self._grab:
            return
        if self._grab[0] == "width":
            self.resize_to(abs(e.x_root - self._grab[1]))
        else:
            self.move_to(e.x_root - self._grab[1], e.y_root - self._grab[2], self.root.winfo_height())

    def _commit(self) -> None:
        self._grab = None
        self.commit()

    # ---------- API ----------
    def show_caption(self, primary: str, secondary: str) -> None:
        self.text = (primary, secondary)
        self.refresh()
        if self._after_id:
            self.root.after_cancel(self._after_id)
        hold = max(3000, min(9000, 1500 + 60 * (len(primary) + len(secondary))))
        self._after_id = self.root.after(hold, self.clear)

    def clear(self) -> None:
        if self._after_id:
            self.root.after_cancel(self._after_id)
            self._after_id = None
        self.text = ("", "")
        self.refresh()

    def refresh(self) -> None:
        """Metni ve konumu ekrana yansıtır."""
        primary, secondary = self.text
        if self.moving and not primary:
            primary = self.move_hint  # taşırken tutulacak bir şey olsun
        if primary and self.visible:
            w = self.rect(1).w
            self._draw(primary, secondary, w)
            self.root.update_idletasks()
            r = self.rect(self.root.winfo_reqheight())
            self.root.geometry(f"{r.w}x{r.h}+{r.x}+{r.y}")
            self.root.update_idletasks()
            self._show(True, r)
        elif self._shown:
            self._show(False)
        self.on_change()

    def opacity(self) -> float:
        """Arka plan kapalıyken yazı soluklaşmasın."""
        return float(self.cfg.get("overlay.opacity", 0.75)) if self.colors()[2] else 1.0

    def colors(self) -> tuple[str, str, str | None, str | None]:
        """(üst satır, alt satır, zemin, kontur); kapatılan zemin/kontur None'dır."""
        first, second, bg, line = STYLES.get(self.cfg.get("overlay.style"), STYLES["classic"])
        return first, second, bg if self.cfg.get("overlay.box", True) else None, line if self.cfg.get("overlay.outline", True) else None

    def _draw(self, primary: str, secondary: str, w: int) -> None:
        c = self.canvas
        c.delete("all")
        *fg, bg, line = self.colors()
        boxless = bg is None and not self.moving  # taşırken kutu görünür: saydam piksel fareyi yakalamaz
        self.root.wm_attributes("-transparentcolor", _KEY if boxless else "")
        c.configure(bg=_KEY if boxless else bg or "#000000")
        y, o = int(7 * self.scale), max(1, round(abs(self.fonts[0].cget("size")) / 14))
        for text, font, color in zip((primary, secondary), self.fonts, fg):
            if not text:
                continue
            opts = dict(text=self._tail(text, font, w - 28), font=font, anchor="n", justify="center", width=w - 28)
            if line and not bg:
                for dx, dy in ((-o, 0), (o, 0), (0, -o), (0, o), (-o, -o), (o, -o), (-o, o), (o, o)):
                    c.create_text(w / 2 + dx, y + dy, fill=line, **opts)
            y = c.bbox(c.create_text(w / 2, y, fill=color, **opts))[3]
        c.configure(width=w, height=y + int(7 * self.scale))

    def _tail(self, text: str, font, width: int) -> str:
        """Metnin son MAX_LINES satırı. Satırlar aynı yerden bölünür, yazı uzarken sözcükler zıplamaz."""
        c, step = self.canvas, font.metrics("linespace")
        item = c.create_text(0, 0, text=text, font=font, anchor="nw", width=width)
        extra = round((c.bbox(item)[3] - c.bbox(item)[1]) / step) - MAX_LINES
        start = c.index(item, f"@0,{int((extra + .5) * step)}") if extra > 0 else 0
        c.delete(item)
        return text[start:].lstrip()

    def set_moving(self, on: bool) -> None:
        self.moving = on
        if on:
            self.visible = True
        self.root.configure(highlightthickness=2 if on else 0)
        self._set_exstyle()
        self.refresh()

    def set_visible(self, on: bool) -> None:
        self.visible = on
        self.refresh()

    def apply_style(self) -> None:
        size = int(self.cfg.get("overlay.font_size", 18))
        px = self.scale * 96 / 72  # negatif boyut = piksel: panelin yazı ölçeğinden bağımsız
        for font, k in zip(self.fonts, (1, .82)):
            font.configure(size=-max(8, round(size * k * px)), family=self.cfg.get("overlay.font", "Segoe UI"),
                           weight="bold" if self.cfg.get("overlay.bold") else "normal",
                           slant="italic" if self.cfg.get("overlay.italic") else "roman")
        if self._shown:
            self.root.wm_attributes("-alpha", self.opacity())
