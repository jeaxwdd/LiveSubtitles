"""Panelin çizim ve animasyon bileşenleri (yalnızca Tk + numpy; ek paket gerekmez)."""
from __future__ import annotations

import ctypes
import tkinter as tk
import unicodedata
from functools import lru_cache
from tkinter import font as tkfont
from typing import Callable

import numpy as np

ROOM, PANEL, RAISED, HOVER = "#1d1a29", "#282438", "#3a3550", "#4a4466"
YELLOW, YELLOW_HI, INK = "#ffd65a", "#ffe48f", "#1d1a29"
TEXT, MUTED, GREEN, CORAL = "#f4f1fb", "#b3adc8", "#7bd88f", "#ff8f80"
FONT, ICONS = "Segoe UI", "Segoe MDL2 Assets"


# ---------------------------------------------------------------- animasyon
def _motion_enabled() -> bool:
    """Windows'ta 'animasyonları göster' kapalıysa animasyon yapma."""
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)


def animate(widget, ms: int, step: Callable[[float], None]) -> None:
    """step(0..1) yumuşayarak çağrılır; aynı widget'taki önceki animasyonun yerine geçer. Bitince timer kalmaz."""
    if job := getattr(widget, "_anim", None):
        widget.after_cancel(job)
    widget._anim = None
    if not _motion_enabled():
        return step(1.0)
    frames = max(1, ms // 15)

    def tick(i=1):
        widget._anim = None
        step(1 - (1 - i / frames) ** 3)
        if i < frames:
            widget._anim = widget.after(15, tick, i + 1)
    tick()


def _rgb(c: str) -> np.ndarray:
    return np.array([int(c[i:i + 2], 16) for i in (1, 3, 5)], float)


def mix(a: str, b: str, t: float) -> str:
    return "#%02x%02x%02x" % tuple(int(round(v)) for v in _rgb(a) * (1 - t) + _rgb(b) * t)


# ---------------------------------------------------------------- görseller
def _coverage(w: int, h: int, r: float) -> np.ndarray:
    """Kenarı yumuşatılmış yuvarlak dikdörtgen maskesi (Tk canvas'ı kenar yumuşatma yapmaz)."""
    x = np.abs(np.arange(w) + .5 - w / 2) - (w / 2 - r)
    y = np.abs(np.arange(h) + .5 - h / 2)[:, None] - (h / 2 - r)
    d = np.hypot(np.maximum(x, 0), np.maximum(y, 0)) + np.minimum(np.maximum(x, y), 0) - r
    return np.clip(.5 - d, 0, 1)[..., None]


def photo(pixels: np.ndarray) -> tk.PhotoImage:
    h, w = pixels.shape[:2]
    return tk.PhotoImage(data=b"P6 %d %d 255 " % (w, h) + pixels.round().astype(np.uint8).tobytes(), format="ppm")


@lru_cache(maxsize=400)
def rounded(w: int, h: int, r: int, fill: str, bg: str, ring: str = "") -> tk.PhotoImage:
    px = _rgb(bg) * np.ones((h, w, 1))
    if ring:
        m = _coverage(w, h, r)
        px = px * (1 - m) + _rgb(ring) * m
        m = np.zeros((h, w, 1))
        m[2:-2, 2:-2] = _coverage(w - 4, h - 4, max(1, r - 2))
    else:
        m = _coverage(w, h, r)
    return photo(px * (1 - m) + _rgb(fill) * m)


@lru_cache(maxsize=80)
def toggle(w: int, h: int, t: float, bg: str, ring: str) -> tk.PhotoImage:
    """Anahtarın tek parça görüntüsü; t: 0 kapalı, 1 açık."""
    m = _coverage(w, h, h // 2)
    px = _rgb(bg) * (1 - m) + _rgb(ring or mix(RAISED, YELLOW, t)) * m
    if ring:
        m = np.zeros((h, w, 1))
        m[2:-2, 2:-2] = _coverage(w - 4, h - 4, h // 2 - 2)
        px = px * (1 - m) + _rgb(mix(RAISED, YELLOW, t)) * m
    pad, d = max(3, h // 7), h - 2 * max(3, h // 7)
    x = round(pad + (w - d - 2 * pad) * t)
    m = np.zeros((h, w, 1))
    m[pad:pad + d, x:x + d] = _coverage(d, d, d // 2)
    return photo(px * (1 - m) + _rgb(INK if t > .5 else TEXT) * m)


@lru_cache(maxsize=4)
def scene(w: int, h: int) -> tk.PhotoImage:
    """Mini ekrandaki film karesi: alacakaranlıkta tepeler."""
    y, x = np.mgrid[0:h, 0:w] / np.array([h, w], float)[:, None, None]
    t = np.clip(y / .75, 0, 1)[..., None]
    px = _rgb("#3b3566") * (1 - t) + _rgb("#e58a6b") * t
    sun = np.clip((.11 - np.hypot((x - .68) * w / h, y - .5)) * h / 1.5, 0, 1)[..., None]
    px = px * (1 - sun) + _rgb("#ffd9a0") * sun
    for base, amp, freq, phase, color in ((.62, .07, 7, .6, "#6d4a72"), (.72, .06, 11, 2.2, "#45345c"), (.84, .05, 6, 4.0, "#282240")):
        ridge = base - amp * np.sin(x * freq + phase) - amp * .35 * np.sin(x * freq * 2.7 + phase)
        m = np.clip((y - ridge) * h, 0, 1)[..., None]
        px = px * (1 - m) + _rgb(color) * m
    return photo(px)


STAGE_PAD = 32


def glow(w: int, h: int, boxes: list[tuple[int, int, int, int]], bg: str) -> tk.PhotoImage:
    """Perdeden odaya yayılan ışık: ekranların çevresinde yumuşakça sönen sıcak parıltı."""
    y, x = np.mgrid[0:h, 0:w]
    d = np.min([np.hypot(np.maximum(np.maximum(l - x, x - r), 0), np.maximum(np.maximum(t - y, y - b), 0)) for l, t, r, b in boxes], axis=0)
    m = (.42 * np.clip(1 - d / (STAGE_PAD - 1), 0, 1) ** 2)[..., None]  # tuvalin kenarına varmadan biter
    return photo(_rgb(bg) * (1 - m) + _rgb("#d9806a") * m)


# ---------------------------------------------------------------- bileşenler
class Button(tk.Label):
    """Yuvarlak, üzerine gelince yumuşakça renk değiştiren, klavyeyle de kullanılabilen düğme."""
    KINDS = {"primary": (YELLOW, YELLOW_HI, INK), "soft": (RAISED, HOVER, TEXT), "stop": (CORAL, "#ffb0a5", INK)}

    def __init__(self, parent, text: str, command, kind="soft", size=10, padx=16, pady=8, scale=1.0, width=0, family=FONT):
        self._bg = parent.cget("bg")
        self._font = tkfont.Font(family=family, size=size, weight="normal" if family == ICONS else "bold")
        self._pad = (int(padx * scale), int(pady * scale))
        self._minw = int(width * scale)
        self._hover, self._enabled, self._t, self._focus = False, True, 0.0, False
        self._command, self._kind = command, kind
        super().__init__(parent, bg=self._bg, font=self._font, compound="center", bd=0, padx=0, pady=0,
                         takefocus=1, cursor="hand2", highlightthickness=0)
        self.set(text)
        self.bind("<Enter>", lambda e: self._to(1.0))
        self.bind("<Leave>", lambda e: self._to(0.0))
        self.bind("<ButtonPress-1>", lambda e: self._paint(.35))
        self.bind("<ButtonRelease-1>", self._release)
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda e: self._fire())
        self.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.bind("<FocusOut>", lambda e: self._set_focus(False))

    def set(self, text: str | None = None, kind: str | None = None, enabled: bool | None = None) -> None:
        if text is not None:
            self.configure(text=text)
        self._kind = kind or self._kind
        if enabled is not None:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow", takefocus=int(enabled))
        self._size = (max(self._minw, self._font.measure(self.cget("text")) + 2 * self._pad[0]),
                      self._font.metrics("linespace") + 2 * self._pad[1])
        self._paint(self._t)

    def _to(self, target: float) -> None:
        start = self._t
        animate(self, 130, lambda p: self._paint(start + (target - start) * p))

    def _paint(self, t: float) -> None:
        self._t = t
        base, hi, fg = self.KINDS[self._kind]
        fill = mix(base, hi, round(t * 8) / 8) if self._enabled else mix(self._bg, RAISED, .45)
        self._img = rounded(*self._size, min(self._size[1] // 2, 14), fill, self._bg, TEXT if self._focus else "")
        self.configure(image=self._img, fg=fg if self._enabled else MUTED)

    def _set_focus(self, on: bool) -> None:
        self._focus = on
        self._paint(self._t)

    def _release(self, e) -> None:
        self._paint(1.0)
        if 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self._fire()

    def _fire(self) -> None:
        if self._enabled:
            self._command()


class Segmented(tk.Canvas):
    """Yan yana seçenekler; sarı işaret seçilene kayar. Bulunduğu alana göre esner; ok tuşlarıyla da çalışır."""

    def __init__(self, parent, options: dict, value: str, command, scale=1.0, width=300):
        self._ch, self._scale = int(38 * scale), scale
        super().__init__(parent, width=int(width * scale), height=self._ch, bg=parent.cget("bg"), highlightthickness=0, takefocus=1, cursor="hand2")
        self._keys, self._command = list(options), command
        self._font = tkfont.Font(family=FONT, size=10, weight="bold")
        self._ring = self.create_image(0, 0, anchor="nw")
        self._pill = self.create_image(0, 3, anchor="nw")
        self._texts = [self.create_text(0, self._ch / 2, text=t, font=self._font) for t in options.values()]
        self._pos, self._focused = None, False
        self._layout(int(width * scale))
        self.select(value, notify=False)
        self.bind("<Configure>", lambda e: e.width != self._cw and self._layout(e.width))
        self.bind("<Button-1>", lambda e: (self.focus_set(), self.select(self._keys[min(len(self._keys) - 1, max(0, int(e.x // self._seg)))])))
        self.bind("<Left>", lambda e: self._shift(-1))
        self.bind("<Right>", lambda e: self._shift(1))
        self.bind("<FocusIn>", lambda e: self._focus(True))
        self.bind("<FocusOut>", lambda e: self._focus(False))

    def _layout(self, w: int) -> None:
        self._cw, self._seg = w, w / len(self._keys)
        size = 10
        self._font.configure(size=size)
        while size > 7 and max(self._font.measure(self.itemcget(t, "text")) for t in self._texts) > self._seg - 14 * self._scale:
            size -= 1  # uzun çeviriler sığsın
            self._font.configure(size=size)
        self._pill_img = rounded(max(8, int(self._seg) - 6), self._ch - 6, 11, YELLOW, RAISED)
        self.itemconfigure(self._pill, image=self._pill_img)
        for i, t in enumerate(self._texts):
            self.coords(t, self._seg * (i + .5), self._ch / 2)
        self._focus(self._focused)
        if self._pos is not None:
            self._place(self._pos)

    def _place(self, pos: float) -> None:
        self._pos = pos
        self.coords(self._pill, self._seg * pos + 3, 3)

    def _focus(self, on: bool) -> None:
        self._focused = on
        self._track = rounded(self._cw, self._ch, 14, RAISED, self.cget("bg"), TEXT if on else "")
        self.itemconfigure(self._ring, image=self._track)

    def _shift(self, d: int) -> None:
        self.select(self._keys[max(0, min(len(self._keys) - 1, self._keys.index(self.value) + d))])

    def select(self, key: str, notify=True) -> None:
        key = key if key in self._keys else self._keys[0]
        i = self._keys.index(key)
        self.value = key
        for j, t in enumerate(self._texts):
            self.itemconfigure(t, fill=INK if i == j else TEXT)
        start = self._pos
        self._place(i) if start is None else animate(self, 180, lambda p: self._place(start + (i - start) * p))
        if notify:
            self._command(key)


def _plain(text: str) -> str:
    """Aramada harf boyu ve işaretler fark etmez: "ingilizce" yazınca "İngilizce" de bulunur."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c)).replace("ı", "i").strip()


class Picker(tk.Canvas):
    """Açılır liste: yuvarlak kutu, uzun listelerde yazarak arama, klavye desteği."""

    def __init__(self, parent, options: dict, value: str, command, scale=1.0, width=200, search_hint="", aliases: dict | None = None):
        self._ch, self._s = int(38 * scale), scale
        super().__init__(parent, width=int(width * scale), height=self._ch, bg=parent.cget("bg"), highlightthickness=0, takefocus=1, cursor="hand2")
        self._opts, self._command, self._hint, self._alias = options, command, search_hint, aliases or {}
        self._font = tkfont.Font(family=FONT, size=11)
        self._bgimg = self.create_image(0, 0, anchor="nw")
        self._label = self.create_text(int(14 * scale), self._ch / 2, anchor="w", fill=TEXT, font=self._font)
        self._chev = self.create_text(0, self._ch / 2, text="\ue70d", fill=YELLOW, font=(ICONS, 8))
        self._hover, self._cw, self._closed_at, self.pop = False, int(width * scale), 0, None
        self.set(value)
        self.bind("<Configure>", lambda e: self._paint(e.width))
        for ev, on in (("<Enter>", True), ("<Leave>", False)):
            self.bind(ev, lambda e, on=on: self._set_hover(on))
        for ev in ("<FocusIn>", "<FocusOut>"):
            self.bind(ev, lambda e: self._paint())
        for ev in ("<Button-1>", "<Return>", "<space>", "<Down>"):
            self.bind(ev, self._toggle)

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        self._paint()

    def _paint(self, w: int = 0) -> None:
        self._cw = w or self._cw
        ring = TEXT if self.focus_displayof() is self else ""
        self._img = rounded(self._cw, self._ch, 12, HOVER if self._hover else RAISED, self.cget("bg"), ring)
        self.itemconfigure(self._bgimg, image=self._img)
        self.coords(self._chev, self._cw - 18 * self._s, self._ch / 2)
        text, room = self._opts.get(self.value, self.value), self._cw - 44 * self._s
        if self._font.measure(text) > room:
            while text and self._font.measure(text + "…") > room:
                text = text[:-1]
            text += "…"
        self.itemconfigure(self._label, text=text)

    def set(self, value: str) -> None:
        self.value = value
        self._paint()

    def _toggle(self, e) -> None:
        if self.pop:
            self._close()
        elif e.time - self._closed_at > 250 or e.type != tk.EventType.ButtonPress:  # kapatan tıklama yeniden açmasın
            self._open()

    def _open(self) -> None:
        s = self._s
        pop = self.pop = tk.Toplevel(self, bg=HOVER)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        body = tk.Frame(pop, bg=PANEL)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        self._row, search = int(34 * s), len(self._opts) > 12
        self._query = tk.StringVar(pop)
        if search:
            bar = tk.Frame(body, bg=RAISED)
            bar.pack(fill="x", padx=int(8 * s), pady=int(8 * s))
            tk.Label(bar, text="\ue721", font=(ICONS, 10), bg=RAISED, fg=MUTED).pack(side="left", padx=(int(10 * s), 0))
            focus = tk.Entry(bar, textvariable=self._query, bg=RAISED, fg=TEXT, insertbackground=YELLOW, relief="flat", font=(FONT, 11), width=8)
            focus.pack(side="left", fill="x", expand=True, padx=int(8 * s), ipady=int(6 * s))
            hint = tk.Label(focus, text=self._hint, font=(FONT, 11), bg=RAISED, fg=MUTED, cursor="xterm")
            hint.place(x=3, rely=.5, anchor="w")
            hint.bind("<Button-1>", lambda e: focus.focus_set())
            self._query.trace_add("write", lambda *_: (hint.place_forget() if self._query.get() else hint.place(x=3, rely=.5, anchor="w"), self._fill()))
        w, rows = max(self._cw, int(280 * s)), min(8, len(self._opts))
        self._list = tk.Canvas(body, bg=PANEL, highlightthickness=0, width=w - 2, height=rows * self._row + 8, yscrollincrement=1)
        self._list.pack(fill="both", expand=True)
        if not search:
            focus = self._list
        self._w_list = w
        self._fill(first=True)
        pop.update_idletasks()
        h, x, y = pop.winfo_reqheight(), self.winfo_rootx(), self.winfo_rooty() + self._ch + 4
        if y + h > self.winfo_screenheight() - 40:
            y = max(0, self.winfo_rooty() - h - 4)
        pop.geometry(f"{w}x{h}+{x}+{y}")
        self._list.bind("<Motion>", lambda e: self._mark(int(self._list.canvasy(e.y) - 4) // self._row))
        self._list.bind("<Button-1>", lambda e: self._pick())
        pop.bind("<MouseWheel>", lambda e: self._scroll(round(-e.delta / 120 * self._row)))
        pop.bind("<Down>", lambda e: self._mark(self._i + 1, True))
        pop.bind("<Up>", lambda e: self._mark(self._i - 1, True))
        pop.bind("<Return>", lambda e: self._pick())
        pop.bind("<Escape>", lambda e: self._close(True))
        pop.bind("<FocusOut>", lambda e: self.after(1, self._lost))
        focus.focus_force()

    def _lost(self) -> None:
        if self.pop and not str(self.focus_get() or "").startswith(str(self.pop)):
            self._close()

    def _close(self, refocus=False) -> None:
        if pop := self.pop:
            self.pop = None
            self._closed_at = ctypes.windll.kernel32.GetTickCount()
            pop.destroy()
            if refocus:
                self.focus_force()

    def _fill(self, first=False) -> None:
        q, c = _plain(self._query.get()), self._list
        self._shown = [k for k, name in self._opts.items() if q in _plain(name) or q in _plain(self._alias.get(k, "")) or k == q]
        c.delete("all")
        self._mark_img = rounded(self._w_list - 14, self._row, 9, RAISED, PANEL)
        self._mark_id = c.create_image(6, -99, anchor="nw", image=self._mark_img)
        for i, k in enumerate(self._shown):
            y = 4 + i * self._row + self._row / 2
            c.create_text(int(16 * self._s), y, anchor="w", text=self._opts[k], fill=YELLOW if k == self.value else TEXT, font=self._font)
            if (alias := self._alias.get(k, "")) != self._opts[k]:
                x = int(16 * self._s) + self._font.measure(self._opts[k]) + int(10 * self._s)
                c.create_text(x, y, anchor="w", text=alias, fill=MUTED, font=(FONT, 9))
            if k == self.value:
                c.create_text(self._w_list - 24 * self._s, y, text="\ue73e", fill=YELLOW, font=(ICONS, 10))
        self._bar_id = c.create_rectangle(0, 0, 0, 0, fill=HOVER, outline="")
        self._total = len(self._shown) * self._row + 8
        c.configure(scrollregion=(0, 0, self._w_list, max(self._total, int(c.cget("height")))))
        c.yview_moveto(0)
        self._i = 0
        self._mark(self._shown.index(self.value) if first and self.value in self._shown else 0, True)

    def _mark(self, i: int, reveal=False) -> None:
        if not self._shown:
            return
        i = self._i = max(0, min(len(self._shown) - 1, i))
        y, view, top = 4 + i * self._row, int(self._list.cget("height")), self._list.canvasy(0)
        self._list.coords(self._mark_id, 6, y)
        if reveal:
            self._scroll(int(y - 4 - top if y < top + 4 else max(0, y + self._row + 4 - top - view)))

    def _scroll(self, d: int) -> None:
        c, view = self._list, int(self._list.cget("height"))
        c.yview_scroll(d, "units")
        if self._total > view:
            top = c.canvasy(0)
            y = top + 4 + (view - 8) * top / self._total
            c.coords(self._bar_id, self._w_list - 7, y, self._w_list - 4, y + (view - 8) * view / self._total)

    def _pick(self) -> None:
        if self._shown:
            key = self._shown[self._i]
            self._close(True)
            self.set(key)
            self._command(key)


class Wave(tk.Canvas):
    """Duyulan sesin son birkaç saniyesi. push() çağrılmadıkça iş yapmaz."""
    BARS = 34

    def __init__(self, parent, scale=1.0, width=250, height=44):
        self._cw, self._ch = int(width * scale), int(height * scale)
        super().__init__(parent, width=self._cw, height=self._ch, bg=parent.cget("bg"), highlightthickness=0)
        self._levels, self._gap = [0.0] * self.BARS, self._cw / self.BARS
        self._ids = [self.create_line(0, 0, 0, 0, width=max(2, self._gap * .5), capstyle="round") for _ in range(self.BARS)]
        self.live = True
        self.push(None)

    def push(self, level: float | None) -> None:
        """None: dinlenmiyor."""
        self._levels = [0.0] * self.BARS if level is None else self._levels[1:] + [level]
        for i, (item, v) in enumerate(zip(self._ids, self._levels)):
            x, h = self._gap * (i + .5), 1 + v * (self._ch / 2 - 5)
            self.coords(item, x, self._ch / 2 - h, x, self._ch / 2 + h)
        if self.live != (level is not None):
            self.live = level is not None
            for i, item in enumerate(self._ids):  # eskiler söner, yeniler parlak
                self.itemconfigure(item, fill=mix(RAISED, YELLOW, .25 + .75 * i / self.BARS) if self.live else RAISED)


class Switch(tk.Frame):
    """Aç/kapa anahtarı; etiketi de tıklanır."""

    def __init__(self, parent, text: str, on: bool, command, scale=1.0):
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, cursor="hand2")
        self._cw, self._ch = int(42 * scale), int(24 * scale)
        self._c = tk.Canvas(self, width=self._cw, height=self._ch, bg=bg, highlightthickness=0, takefocus=1)
        self._c.pack(side="left")
        label = tk.Label(self, text=text, bg=bg, fg=TEXT, font=(FONT, 10))
        label.pack(side="left", padx=(10, 0))
        self._pic = self._c.create_image(0, 0, anchor="nw")
        self._t, self._focused, self.on, self._command = float(on), False, on, command
        self._paint(self._t)
        for w in (self, self._c, label):
            w.bind("<Button-1>", lambda e: self._click())
        for key in ("<space>", "<Return>"):
            self._c.bind(key, lambda e: self._click())
        self._c.bind("<FocusIn>", lambda e: self._focus(True))
        self._c.bind("<FocusOut>", lambda e: self._focus(False))

    def _click(self) -> None:
        self.set(not self.on)
        self._command(self.on)

    def _focus(self, on: bool) -> None:
        self._focused = on
        self._paint(self._t)

    def set(self, on: bool) -> None:
        self.on, start = on, self._t
        animate(self, 150, lambda p: self._paint(start + (on - start) * p))

    def _paint(self, t: float) -> None:
        self._t = t
        self._img = toggle(self._cw, self._ch, round(t * 12) / 12, self._c.cget("bg"), TEXT if self._focused else "")
        self._c.itemconfigure(self._pic, image=self._img)


class Slider(tk.Canvas):
    """Sürüklerken on_drag, bırakınca on_commit çağrılır."""

    def __init__(self, parent, lo, hi, value, on_drag, on_commit, scale=1.0, width=300):
        self._r = int(9 * scale)
        self._len = int(width * scale)
        bg = parent.cget("bg")
        super().__init__(parent, width=self._len, height=self._r * 2 + 6, bg=bg, highlightthickness=0, takefocus=1, cursor="hand2")
        self._lo, self._hi, self.value = lo, hi, value
        self._on_drag, self._on_commit = on_drag, on_commit
        y, self._y = self._r + 3, self._r + 3
        self.create_line(self._r, y, self._len - self._r, y, width=4, fill=RAISED, capstyle="round")
        self._fill = self.create_line(self._r, y, self._r, y, width=4, fill=YELLOW, capstyle="round")
        self._knobs = [rounded(self._r * 2, self._r * 2, self._r, c, bg) for c in (YELLOW, TEXT)]
        self._knob = self.create_image(0, y, image=self._knobs[0])
        self.set(value)
        self.bind("<Button-1>", lambda e: (self.focus_set(), self._mouse(e)))
        self.bind("<B1-Motion>", self._mouse)
        self.bind("<ButtonRelease-1>", lambda e: self._on_commit())
        for key, d in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda e, d=d: (self._change(self.value + d * (self._hi - self._lo) / 40), self._on_commit()))
        self.bind("<FocusIn>", lambda e: self.itemconfigure(self._knob, image=self._knobs[1]))
        self.bind("<FocusOut>", lambda e: self.itemconfigure(self._knob, image=self._knobs[0]))

    def _mouse(self, e) -> None:
        self._change(self._lo + (e.x - self._r) / (self._len - 2 * self._r) * (self._hi - self._lo))

    def _change(self, v: float) -> None:
        self.set(v)
        self._on_drag(self.value)

    def set(self, v: float) -> None:
        self.value = max(self._lo, min(self._hi, v))
        x = self._r + (self.value - self._lo) / (self._hi - self._lo) * (self._len - 2 * self._r)
        self.coords(self._fill, self._r, self._y, x, self._y)
        self.coords(self._knob, x, self._y)


class Stage(tk.Canvas):
    """Ekran(lar)ın minyatürü. Altyazı kutusu tutulup taşınır, kenarından genişletilir; gerçek altyazı eşzamanlı oynar."""

    def __init__(self, parent, overlay, monitors_fn, sample: Callable[[], tuple[str, str]], height: int):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, height=height, width=200)
        self._ov, self._monitors, self._sample = overlay, monitors_fn, sample
        self._grab = self._job = None
        self._box = (0, 0, 0, 0)
        self._fonts = (tkfont.Font(family=FONT, weight="bold"), tkfont.Font(family=FONT))
        self.bind("<Configure>", lambda e: self._later())
        self.bind("<Motion>", self._cursor)
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)

    def _later(self) -> None:
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(150 if hasattr(self, "_k") else 10, self.rebuild)  # sürüklerken değil, bitince çiz

    def rebuild(self) -> None:
        """Ekran düzenini çizer (boyut veya monitör değişince)."""
        self._job = None
        self.delete("all")
        mons = self._mons = [m[0] for m in self._monitors()]
        self._vx, self._vy = min(m.x for m in mons), min(m.y for m in mons)
        vw, vh = max(m.x + m.w for m in mons) - self._vx, max(m.y + m.h for m in mons) - self._vy
        W, H = self.winfo_width(), self.winfo_height()
        self._k = min((W - 2 * STAGE_PAD) / vw, (H - 2 * STAGE_PAD) / vh)
        self._ox, self._oy = (W - vw * self._k) / 2, (H - vh * self._k) / 2
        boxes = [(*self._pt(m.x, m.y), *self._pt(m.x + m.w, m.y + m.h)) for m in mons]
        self._imgs = [glow(W, H, boxes, self.cget("bg"))]
        self.create_image(0, 0, anchor="nw", image=self._imgs[0])
        for m in mons:
            x, y = self._pt(m.x, m.y)
            w, h = int(m.w * self._k), int(m.h * self._k)
            if w < 8 or h < 8:
                return
            self._imgs += [scene(w, h)]
            self.create_rectangle(x - 3, y - 3, x + w + 2, y + h + 2, fill=INK, outline="")
            self.create_image(x, y, anchor="nw", image=self._imgs[-1])
        self.redraw()

    def _pt(self, x, y) -> tuple[int, int]:
        return int(self._ox + (x - self._vx) * self._k), int(self._oy + (y - self._vy) * self._k)

    def redraw(self) -> None:
        """Yalnızca altyazı kutusunu çizer."""
        if self._job or not hasattr(self, "_k") or not self.winfo_viewable():
            return
        if self._mons != [m[0] for m in self._monitors()]:  # ekran takıldı, çıkarıldı veya çözünürlük değişti
            return self._later()
        self.delete("cap")
        ov, k = self._ov, self._k
        w = ov.rect(1).w * k
        primary, secondary = ov.text if ov.text[0] else self._sample()
        for mini, real in zip(self._fonts, ov.fonts):
            mini.configure(**{**real.actual(), "size": -max(6, round(abs(real.cget("size")) * k))})
        *fg, bg, line = ov.colors()
        cx = 0
        ids = [self.create_text(cx, 0, text=t, anchor="n", width=max(30, w - 10), justify="center", font=f, fill=c, tags="cap")
               for t, f, c in zip((primary, secondary), self._fonts, fg) if t]
        heights = [self.bbox(i)[3] - self.bbox(i)[1] for i in ids]
        self._hreal = int((sum(heights) + 8) / k)
        r = ov.rect(self._hreal)
        x, y = self._pt(r.x, r.y)
        x2, y2 = x + int(w), y + sum(heights) + 8
        self._box = (x, y, x2, y2)
        shade = mix("#6d4a72", bg, float(ov.cfg.get("overlay.opacity", .75))) if bg else ""
        self.tag_lower(self.create_rectangle(x, y, x2, y2, fill=shade, outline=YELLOW, width=2 if self._grab else 1, tags="cap"), ids[0])
        for hx in (x, x2):
            self.create_rectangle(hx - 3, (y + y2) / 2 - 8, hx + 3, (y + y2) / 2 + 8, fill=YELLOW, outline="", tags="cap")
        top = y + 4
        for i, h in zip(ids, heights):
            self.coords(i, (x + x2) / 2, top)
            if line and not bg:
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    self.tag_lower(self.create_text((x + x2) / 2 + dx, top + dy, anchor="n", justify="center", fill=line, tags="cap",
                                                    **{o: self.itemcget(i, o) for o in ("text", "font", "width")}), i)
            top += h

    def _hit(self, e) -> str:
        x, y, x2, y2 = self._box
        if not (x - 7 <= e.x <= x2 + 7 and y - 5 <= e.y <= y2 + 5):
            return ""
        return "width" if min(abs(e.x - x), abs(e.x - x2)) < 8 else "move"

    def _cursor(self, e) -> None:
        self.configure(cursor={"": "arrow", "width": "sb_h_double_arrow", "move": "fleur"}[self._hit(e)])

    def _press(self, e) -> None:
        if kind := self._hit(e):
            self._grab = (kind, e.x - self._box[0], e.y - self._box[1])
            self.redraw()

    def _drag(self, e) -> None:
        if not self._grab:
            return
        kind, dx, dy = self._grab
        if kind == "width":
            self._ov.resize_to(abs(e.x - (self._box[0] + self._box[2]) / 2) / self._k)
        else:
            self._ov.move_to((e.x - dx - self._ox) / self._k + self._vx, (e.y - dy - self._oy) / self._k + self._vy, self._hreal)

    def _release(self, _e) -> None:
        if self._grab:
            self._grab = None
            self._ov.commit()
            self.redraw()
