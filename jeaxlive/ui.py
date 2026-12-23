"""Kontrol paneli. Tüm metodlar yalnızca UI thread'inden çağrılır."""
from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes
from tkinter import font as tkfont
from tkinter import ttk

from . import __version__
from .engines import downloaded
from .hardware import ram_usage_mb
from .i18n import _, language_name, system_language
from .overlay import MAX_W, MIN_W, monitors
from .widgets import (CORAL, FONT, GREEN, HOVER, ICONS, MUTED, PANEL, RAISED, ROOM, TEXT, YELLOW, Button, Picker, Segmented,
                      Slider, Stage, Switch, Wave, animate, rounded)

STATUS_COLORS = {"idle": MUTED, "live": GREEN, "busy": YELLOW, "error": CORAL}
PROFILES = {"movie": ("Film", "Cümlelerin bitmesini bekler; film ve dizi için dengeli."),
            "livestream": ("Yayın", "Kısa parçalarla çevirir; gecikme en az."),
            "technical": ("Ders", "Uzun cümleleri bölmez; anlatım ve eğitim için.")}
MODES = {"auto": ("Otomatik", "Dil paketi kuruluysa bu bilgisayarda, değilse webde çevirir."),
         "online": ("Web", "Google veya MyMemory ile çevirir. Konuşma metni bu servislere gider."),
         "offline": ("Çevrimdışı", "Metin bilgisayardan çıkmaz. Modeller sayfasından dil paketi gerekir.")}
FONTS = ("Segoe UI", "Arial", "Verdana", "Tahoma", "Trebuchet MS", "Calibri", "Bahnschrift", "Georgia", "Cambria",
         "Times New Roman", "Comic Sans MS", "Consolas", "Impact")
STYLE_NAMES = {"classic": "Klasik", "yellow": "Sarı", "light": "Açık"}
PAGES = {"home": ("Çeviri", "\ue8c1"), "look": ("Altyazı", "\ue7f0"), "models": ("Modeller", "\ue950"), "settings": ("Ayarlar", "\ue713")}
RATINGS = {"tiny": (5, 1), "base": (4, 2), "small": (2, 4), "medium": (1, 4), "turbo": (3, 5)}  # (hız, doğruluk) / 5
HOTKEYS = {"toggle_start": "Çeviriyi başlat / durdur", "toggle_overlay": "Altyazıyı göster / gizle",
           "toggle_dual": "Tek / çift altyazı", "cycle_profile": "Kullanım profilini değiştir",
           "reset_position": "Altyazı konumunu sıfırla"}


class MainWindow:
    def __init__(self, app, root: tk.Tk, scale: float):
        self.app, self.cfg, self.root, self.scale = app, app.cfg, root, scale
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(self.px(1140), sw - 40), min(self.px(760), sh - 90)
        root.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - 30)}")
        root.minsize(min(self.px(1040), w), min(self.px(600), h))
        root.configure(bg=ROOM)
        if app.icon_path:
            root.iconbitmap(default=str(app.icon_path))
        self._dark_title()
        self._style()
        self.lang_names = {k: language_name(k) for k in app.catalog.subtitle_languages}  # "日本語" yanında "Japonca"
        self.shell = None
        self.page = "home"
        self.status = ("Hazır", (), "idle")
        self.latency = None
        self._level = 0.0
        root.bind("<MouseWheel>", self._wheel)
        self.build()
        self._tick()

    def px(self, n: float) -> int:
        return int(n * self.scale)

    def _dark_title(self) -> None:
        """Pencere çubuğu panelin rengine uysun (eski Windows sürümleri yok sayar)."""
        self.root.update_idletasks()
        hwnd = wintypes.HWND(int(self.root.wm_frame(), 16))
        r, g, b = (int(ROOM[i:i + 2], 16) for i in (1, 3, 5))
        for attr, value in ((20, 1), (35, b << 16 | g << 8 | r)):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_int(value)), 4)

    def _style(self) -> None:
        s = ttk.Style(self.root)
        s.theme_use("clam")
        # Dokuz parçalı esneyen yuvarlak kart. Görsel büyük: Tk ortasını döşediği için küçük görsel açılışı 1,5 sn yavaşlatıyordu.
        self._card_img = rounded(640, 480, 18, PANEL, ROOM)
        s.element_create("Card.bg", "image", self._card_img, border=20, width=44, height=44, sticky="nsew")
        s.layout("Card.TFrame", [("Card.bg", {"sticky": "nsew"})])

    # ---------- iskelet ----------
    def build(self) -> None:
        """Arayüzü (yeniden) kurar; dil değişince de çağrılır."""
        if self.shell:
            self.shell.destroy()
        lang = self.ui_language()
        latin = lang not in ("ar", "zh", "ja", "ko") and "Bahnschrift" in tkfont.families(self.root)
        self.display = "Bahnschrift" if latin else FONT
        self.root.title(f"JeaxLiveSubtitles | {_('Canlı çeviri ve çift altyazı')}")
        self.shell = tk.Frame(self.root, bg=ROOM)
        self.shell.pack(fill="both", expand=True)
        side = tk.Frame(self.shell, bg=ROOM, width=self.px(196))
        side.pack(side="left", fill="y", padx=(self.px(14), 0))
        side.pack_propagate(False)
        self._text(side, "JeaxLive\nSubtitles", size=20, family=self.display).pack(anchor="w", padx=self.px(14), pady=(self.px(26), self.px(24)))
        self.nav_box = tk.Canvas(side, bg=ROOM, highlightthickness=0, width=self.px(182), height=self.px(48) * len(PAGES))
        self.nav_box.pack(fill="x")
        self._pill_img = rounded(self.px(180), self.px(42), 13, RAISED, ROOM)
        self._pill = self.nav_box.create_image(0, 0, anchor="nw", image=self._pill_img)
        self._pill_y = None
        content = tk.Frame(self.shell, bg=ROOM)
        content.pack(side="left", fill="both", expand=True, padx=(self.px(14), self.px(18)), pady=self.px(18))
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)
        self.pages, self.nav, self.stages, self._views = {}, {}, [], {}
        font = tkfont.Font(family=FONT, size=12)
        longest = max(font.measure(_(t)) for t, _i in PAGES.values())
        size = 12 if longest < self.px(126) else 10
        for i, (key, (title, icon)) in enumerate(PAGES.items()):
            y = self.px(48) * i + self.px(21)
            ids = self.nav[key] = (
                self.nav_box.create_text(self.px(24), y, text=icon, font=(ICONS, 13)),
                self.nav_box.create_text(self.px(46), y, text=_(title), anchor="w", font=(FONT, size)))
            hit = self.nav_box.create_rectangle(0, y - self.px(21), self.px(182), y + self.px(21), outline="", fill="", tags=key)
            self.nav_box.tag_bind(hit, "<Button-1>", lambda e, k=key: self.show_page(k))
            self.nav_box.tag_bind(hit, "<Enter>", lambda e, ids=ids: (self.nav_box.configure(cursor="hand2"), self._nav_color(ids, TEXT)))
            self.nav_box.tag_bind(hit, "<Leave>", lambda e, ids=ids, k=key: (
                self.nav_box.configure(cursor=""), self._nav_color(ids, TEXT if k == self.page else MUTED)))
            self.root.bind(f"<Control-Key-{i + 1}>", lambda e, k=key: self.show_page(k))
            getattr(self, f"_{key}")(self._scroll_page(content, key))
        self._text(side, __version__, MUTED, 9).pack(side="bottom", anchor="w", padx=self.px(14), pady=self.px(18))
        self.show_page(self.page)
        self._render_status()
        self.set_capturing(self.app.capturing)
        self.set_moving(bool(self.app.overlay and self.app.overlay.moving))

    def ui_language(self) -> str:
        """Ekrandaki dil: 'auto' ise Windows'unki, o da yoksa İngilizce."""
        lang = self.cfg.get("ui_language")
        lang = system_language() if lang == "auto" else lang
        return lang if lang in self.app.catalog.ui_languages else "en"

    def _scroll_page(self, parent, key: str) -> tk.Frame:
        """Sığarsa tüm alanı doldurur, sığmazsa (küçük ekran, uzun çeviri) kaydırılır."""
        view = tk.Canvas(parent, bg=ROOM, highlightthickness=0, yscrollincrement=1)
        page = tk.Frame(view, bg=ROOM)
        item = view.create_window(0, 0, anchor="nw", window=page)
        bar = tk.Frame(view, bg=HOVER, width=self.px(4))

        def fit(_e=None):
            w, h, need = view.winfo_width(), view.winfo_height(), page.winfo_reqheight()
            over = need > h > 1
            view.itemconfigure(item, width=w - (self.px(12) if over else 0), height=max(h, need))
            view.configure(scrollregion=(0, 0, w, max(h, need)))

        def moved(lo, hi):
            lo, hi = float(lo), float(hi)
            bar.place_forget() if hi - lo >= .999 else bar.place(relx=1, rely=lo, relheight=hi - lo, anchor="ne")
        view.configure(yscrollcommand=moved)
        view.bind("<Configure>", fit)
        page.bind("<Configure>", fit)
        self.pages[key], self._views[key] = page, view
        return page

    def _wheel(self, e) -> None:
        if str(e.widget).startswith(str(self.shell)):  # açık listenin kendi kaydırması var
            self._views[self.page].yview_scroll(round(-e.delta / 120 * self.px(60)), "units")

    def _nav_color(self, ids, color) -> None:
        for i in ids:
            self.nav_box.itemconfigure(i, fill=color)

    def show_page(self, key: str) -> None:
        self.page = key
        for name, view in self._views.items():  # yalnızca görünen yerleşimde: pencere 2,5-6 kat hızlı boyutlanır, Tab gizli düğmelere gitmez
            view.grid(row=0, column=0, sticky="nsew") if name == key else view.grid_remove()
        for name, ids in self.nav.items():
            self._nav_color(ids, TEXT if name == key else MUTED)
        self.nav_box.itemconfigure(self.nav[key][0], fill=YELLOW)
        target = self.px(48) * list(PAGES).index(key)
        start = target if self._pill_y is None else self._pill_y

        def step(p):
            self._pill_y = start + (target - start) * p
            self.nav_box.coords(self._pill, 0, self._pill_y)
        animate(self.nav_box, 180, step)
        self.root.after_idle(self.redraw_stages)
        if key == "settings":
            self._refresh_perf()
        elif key == "models":
            self.mark_model(self.cfg.get("offline.model_size"))

    def redraw_stages(self) -> None:
        for s in self.stages:
            if s.winfo_exists():
                s.redraw()

    # ---------- yapı taşları ----------
    def _text(self, parent, text="", fg=TEXT, size=10, bold=False, family=FONT, **kw):
        kw = {"bg": parent.cget("bg"), "bd": 0, "padx": 0, **kw}
        return tk.Label(parent, text=text, fg=fg, font=(family, size, "bold" if bold else "normal"), justify="left", **kw)

    def _para(self, parent, text="", fg=MUTED, size=10, **kw):
        """Bulunduğu genişliğe göre satır atlayan metin; pack(fill="x") ile kullanılır."""
        label = self._text(parent, text, fg, size, anchor="nw", wraplength=self.px(240), **kw)
        label.bind("<Configure>", lambda e: label.configure(wraplength=max(60, e.width - 4)))
        return label

    def _card(self, parent, title="", detail=""):
        outer = ttk.Frame(parent, style="Card.TFrame")
        body = tk.Frame(outer, bg=PANEL)
        body.pack(fill="both", expand=True, padx=self.px(20), pady=self.px(16))
        if title:
            self._text(body, title, size=14, family=self.display).pack(anchor="w", pady=(0, self.px(4 if detail else 10)))
        if detail:
            self._para(body, detail).pack(fill="x", pady=(0, self.px(10)))
        return outer, body

    def _picker(self, parent, options: dict, current: str, on_pick, width=190):
        """Kod -> görünen ad; seçilince hemen uygulanır."""
        return Picker(parent, options, current, on_pick, self.scale, width, _("Dil ara"), self.lang_names)

    def _button(self, parent, text, command, **kw):
        return Button(parent, text, command, scale=self.scale, **kw)

    def _choice(self, parent, label, options: dict, current, command):
        """Kayan seçim çubuğu ve altında seçilenin açıklaması."""
        self._text(parent, label, size=13, family=self.display).pack(anchor="w", pady=(0, self.px(9)))
        note = self._para(parent, "", height=2)

        def pick(key):
            note.configure(text=_(options[key][1]))
            command(key)
        seg = Segmented(parent, {k: _(v[0]) for k, v in options.items()}, current, pick, self.scale, 300)
        note.configure(text=_(options[seg.value][1]))
        seg.pack(fill="x")
        note.pack(fill="x", pady=(self.px(8), 0))
        seg.note = lambda key: note.configure(text=_(options[key][1]))
        return seg

    def _stage(self, parent, height):
        s = Stage(parent, self.app.overlay, monitors, self.app.sample_text, self.px(height))
        self.stages.append(s)
        return s

    # ---------- sayfalar ----------
    def _home(self, page) -> None:
        gap = self.px(14)
        # Alttan yukarı: pencere büyüyünce fazladan yer sahneye kalır.
        choices = tk.Frame(page, bg=ROOM)
        choices.pack(side="bottom", fill="x", pady=(gap, 0))
        choices.columnconfigure((0, 1), weight=1, uniform="c")
        card, body = self._card(choices)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, gap // 2))
        self.seg_profile = self._choice(body, _("Ne izliyorsunuz?"), PROFILES, self.cfg.get("profile"), self.app.apply_profile)
        card, body = self._card(choices)
        card.grid(row=0, column=1, sticky="nsew", padx=(gap - gap // 2, 0))
        self._choice(body, _("Çeviri nerede yapılsın?"), MODES, self.cfg.get("mode"), self.app.set_mode)

        card, body = self._card(page)
        card.pack(side="bottom", fill="x", pady=(gap, 0))
        subs = self.app.catalog.subtitle_languages
        self.lang_pickers = {}
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x")
        for col, label, options, path in ((0, _("Konuşulan dil"), {"auto": _("Otomatik algıla"), **subs}, "languages.source"),
                                          (2, _("Üst satır"), subs, "languages.primary"), (4, _("Alt satır"), subs, "languages.secondary")):
            row.columnconfigure(col, weight=1, uniform="lang")
            self._text(row, label, MUTED).grid(row=0, column=col, sticky="w", pady=(0, self.px(5)))
            p = self.lang_pickers[path] = self._picker(row, options, self.cfg.get(path), lambda v, p=path: self.app.set_language(p, v))
            p.grid(row=1, column=col, sticky="ew")
        self._text(row, "\ue76c", MUTED, 11, family=ICONS).grid(row=1, column=1, padx=self.px(14))
        self._button(row, "\ue8ab", self.app.swap_languages, family=ICONS, size=11, padx=12, pady=10).grid(row=1, column=3, padx=self.px(10))
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x", pady=(self.px(14), 0))
        self.sw_visible = Switch(row, _("Altyazı görünsün"), self.app.overlay.visible, self.app.set_overlay_visible, self.scale)
        self.sw_dual = Switch(row, _("Alt satırı göster"), bool(self.cfg.get("languages.dual_caption")), self.app.set_dual, self.scale)
        live = Switch(row, _("Cümle bitmeden göster"), bool(self.cfg.get("languages.live_preview")),
                      lambda on: self.app.set_language("languages.live_preview", on), self.scale)
        for sw in (self.sw_visible, self.sw_dual, live):
            sw.pack(side="left", padx=(0, self.px(26)))

        card, body = self._card(page)
        card.pack(fill="both", expand=True)
        left = tk.Frame(body, bg=PANEL, width=self.px(290))
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self.status_label = self._para(left, "", TEXT, 22)
        self.status_label.configure(font=(self.display, 22))
        self.status_label.pack(fill="x")
        self.detail_label = self._para(left)
        self.detail_label.pack(fill="x", pady=(self.px(4), 0))
        self.btn_start = self._button(left, "", self.app.toggle_capture, kind="primary", size=13, padx=22, pady=13, width=286)
        self.btn_start.pack(side="bottom", anchor="w")
        self.latency_label = self._text(left, "", MUTED)
        self.latency_label.pack(side="bottom", anchor="w", pady=(0, self.px(12)))
        self.wave = Wave(left, self.scale, 284, 46)
        self.wave.pack(side="bottom", anchor="w", pady=(0, self.px(4)))
        right = tk.Frame(body, bg=PANEL)
        right.pack(side="left", fill="both", expand=True, padx=(self.px(18), 0))
        self._para(right, _("Altyazının yeri için sarı kutuyu sürükleyin, genişliği için kenarından çekin."), size=9).pack(side="bottom", fill="x", padx=self.px(22))
        self._stage(right, 250).pack(fill="both", expand=True)

    def _look(self, page) -> None:
        card, body = self._card(page, _("Yazı"))
        card.pack(side="bottom", fill="x", pady=(self.px(14), 0))
        cols = tk.Frame(body, bg=PANEL)
        cols.pack(fill="x")
        cols.columnconfigure((0, 1), weight=1, uniform="c")
        look = tk.Frame(cols, bg=PANEL)
        look.grid(row=0, column=1, sticky="new", padx=(self.px(20), 0))
        look.columnconfigure(1, weight=1)
        self._text(look, _("Yazı tipi"), MUTED).grid(row=0, column=0, sticky="w", padx=(0, self.px(14)))
        have = set(tkfont.families(self.root))
        self._picker(look, {f: f for f in FONTS if f in have}, self.cfg.get("overlay.font"), lambda v: self.app.set_look("font", v)
                     ).grid(row=0, column=1, sticky="ew")
        self._text(look, _("Stil"), MUTED).grid(row=1, column=0, sticky="w")
        Segmented(look, {k: _(v) for k, v in STYLE_NAMES.items()}, self.cfg.get("overlay.style"),
                  lambda v: self.app.set_look("style", v), self.scale, 260).grid(row=1, column=1, pady=self.px(10), sticky="ew")
        row = tk.Frame(look, bg=PANEL)
        row.grid(row=2, column=0, columnspan=2, sticky="w")
        for i, (text, key) in enumerate(((_("Kalın"), "bold"), (_("İtalik"), "italic"), (_("Arka plan"), "box"), (_("Kontur"), "outline"))):
            Switch(row, text, bool(self.cfg.get(f"overlay.{key}")), lambda on, k=key: self.app.set_look(k, on), self.scale
                   ).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, self.px(26)), pady=self.px(4))
        grid = tk.Frame(cols, bg=PANEL)
        grid.grid(row=0, column=0, sticky="nw")
        self.sl_width = None
        for row, (label, path, lo, hi, fmt, cast) in enumerate((
                (_("Yazı boyutu"), "overlay.font_size", 8, 48, lambda v: f"{v} pt", round),
                (_("Koyuluk"), "overlay.opacity", .3, 1, lambda v: _("%{}", round(v * 100)), lambda v: round(v, 2)),
                (_("Genişlik"), "overlay.width", MIN_W, MAX_W, lambda v: f"{v} px", round))):
            slider, value = self._slider(grid, row, label, path, lo, hi, fmt, cast, self.app.restyle, self.app.preview, 200)
            if path == "overlay.width":
                self.sl_width = (slider, value, fmt)
        card, body = self._card(page, _("Ekrandaki yeri"))
        card.pack(fill="both", expand=True)
        row = tk.Frame(body, bg=PANEL)
        row.pack(side="bottom", fill="x", pady=(self.px(10), 0))
        for text, where in ((_("Üste al"), "top"), (_("Ortala"), "middle"), (_("Alta al"), "bottom")):
            self._button(row, text, lambda w=where: self.app.place_overlay(w)).pack(side="left", padx=(0, self.px(8)))
        self.btn_move = self._button(row, "", self.app.toggle_move, width=190)
        self.btn_move.pack(side="right")
        self._stage(body, 250).pack(fill="both", expand=True)

    def _slider(self, parent, row, label, path, lo, hi, fmt, cast, on_change=lambda: None, on_done=lambda: None, width=320):
        if label:
            self._text(parent, label, MUTED).grid(row=row, column=0, sticky="w", padx=(0, self.px(18)), pady=self.px(8))
        value = self._text(parent, fmt(cast(float(self.cfg.get(path)))), width=7, anchor="w")

        def drag(v):  # canlı önizle, diske bırakınca yaz
            value.configure(text=fmt(cast(v)))
            self.cfg.update({path: cast(v)})
            on_change()

        def commit():
            self.cfg.save_user()
            on_done()
        s = Slider(parent, lo, hi, float(self.cfg.get(path)), drag, commit, self.scale, width)
        s.grid(row=row, column=1, pady=self.px(8))
        value.grid(row=row, column=2, padx=self.px(12))
        return s, value

    def overlay_changed(self) -> None:
        """Altyazı ekranda taşındı, genişletildi veya metni değişti."""
        if self.sl_width:
            slider, value, fmt = self.sl_width
            w = int(self.cfg.get("overlay.width"))
            if round(slider.value) != w:
                slider.set(w)
                value.configure(text=fmt(w))
        self.redraw_stages()

    def _models(self, page) -> None:
        card, body = self._card(page, _("Konuşma tanıma"), _("Büyük model daha doğru ama daha yavaştır. Her model bir kez indirilir."))
        card.pack(fill="x")
        grid = tk.Frame(body, bg=PANEL)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        self.model_buttons, self.model_states = {}, {}
        for col, text in ((2, _("Hız")), (3, _("Doğruluk"))):
            self._text(grid, text, MUTED, 9).grid(row=0, column=col, sticky="w", padx=(0, self.px(26)))
        for i, (key, name) in enumerate([("auto", _("Otomatik"))] + [(k, _(m["label"])) for k, m in self.app.catalog.pack_sizes.items()], 1):
            self._text(grid, name, size=11, bold=True).grid(row=i, column=0, sticky="w", pady=self.px(4))
            state = self.model_states[key] = self._text(grid, "", MUTED)
            state.grid(row=i, column=1, sticky="w", padx=self.px(20))
            if key == "auto":
                state.configure(text=_("Önerilen. Bu bilgisayar için: {}", self.model_name(self.app.hw.recommended_model)))
            for col, score in enumerate(RATINGS.get(key, ()), 2):
                c = tk.Canvas(grid, width=self.px(84), height=self.px(8), bg=PANEL, highlightthickness=0)
                for n in range(5):
                    c.create_rectangle(n * self.px(17), 0, n * self.px(17) + self.px(13), self.px(8), outline="", fill=YELLOW if n < score else RAISED)
                c.grid(row=i, column=col, sticky="w", padx=(0, self.px(26)))
            b = self.model_buttons[key] = self._button(grid, "", lambda k=key: self.app.set_model(k), size=9, pady=7, width=104)
            b.grid(row=i, column=4, pady=self.px(4), sticky="e")
        self.mark_model(self.cfg.get("offline.model_size"))
        self._para(body, _("En iyi model ekran kartını kullanır; arkada başka konuşma veya müzik varken de iyi duyar. Oyunda FPS düşerse Temel'i seçin."), size=9
                   ).pack(fill="x", pady=(self.px(8), 0))
        self.model_status = self._para(body, "", YELLOW)

        card, body = self._card(page, _("Çevrimdışı çeviri"),
                                _("Dil paketi kurunca o diller internetsiz ve anında çevrilir. Paketler yaklaşık 100-500 MB'tır."))
        card.pack(fill="x", pady=(self.px(14), 0))
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x")
        subs, primary = self.app.catalog.subtitle_languages, self.cfg.get("languages.primary")
        src = self._picker(row, subs, "en" if primary != "en" else "tr", lambda v: None, 210)
        dst = self._picker(row, subs, primary, lambda v: None, 210)
        src.pack(side="left")
        self._text(row, "\ue76c", MUTED, 11, family=ICONS).pack(side="left", padx=self.px(12))
        dst.pack(side="left")
        self.btn_pack = self._button(row, _("Paketi indir"), lambda: self.app.install_pack(src.value, dst.value), kind="primary")
        self.btn_pack.pack(side="right")
        self.pack_status = self._para(body, "", YELLOW)
        self.pack_list = tk.Frame(body, bg=PANEL)
        self.pack_list.columnconfigure((0, 1), weight=1, uniform="p")
        self.refresh_packs()

    def model_name(self, key: str) -> str:
        m = self.app.catalog.pack_sizes.get(key)
        return _(m["label"]) if m else key

    def _say(self, label, text: str) -> None:
        """Boşken yer kaplamayan durum satırı."""
        label.configure(text=text)
        label.pack(fill="x", pady=(self.px(10), 0)) if text else label.pack_forget()

    def refresh_packs(self) -> None:
        for w in self.pack_list.winfo_children():
            w.destroy()
        packs, names = self.app.pipeline.router.local.installed(), self.app.catalog.subtitle_languages
        for i, (a, b) in enumerate(packs):
            cell = tk.Frame(self.pack_list, bg=PANEL)
            cell.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, self.px(18)), pady=self.px(3))
            self._text(cell, "\ue73e", GREEN, 10, family=ICONS).pack(side="left")
            self._text(cell, f"{names.get(a, a)}  \u203a  {names.get(b, b)}").pack(side="left", padx=self.px(10))
            self._button(cell, _("Kaldır"), lambda a=a, b=b: self.app.remove_pack(a, b), size=9, pady=5, padx=12).pack(side="right")
        self.pack_list.pack(fill="x", pady=(self.px(12), 0)) if packs else self.pack_list.pack_forget()

    def mark_model(self, selected: str) -> None:
        for key, b in self.model_buttons.items():
            b.set(_("Seçili") if key == selected else _("Kullan"), enabled=key != selected)
            if key != "auto":
                ready = downloaded(key, self.app.hw.device)
                self.model_states[key].configure(text=_("Hazır") if ready else f"{self.app.catalog.pack_sizes[key]['approx_mb']} MB", fg=GREEN if ready else MUTED)

    def set_model_status(self, text: str) -> None:
        self._say(self.model_status, text)
        self.mark_model(self.cfg.get("offline.model_size"))

    def set_pack_status(self, text: str, busy: bool = False) -> None:
        self._say(self.pack_status, text)
        self.btn_pack.set(enabled=not busy)
        if not busy:
            self.refresh_packs()

    def _settings(self, page) -> None:
        gap = self.px(14)
        card, body = self._card(page, _("Uygulamanın dili"))
        card.pack(fill="x")
        grid = tk.Frame(body, bg=PANEL)
        grid.pack(fill="x")
        current = self.ui_language()
        for i, (code, name) in enumerate(self.app.catalog.ui_languages.items()):
            grid.columnconfigure(i % 6, weight=1, uniform="l")
            self._button(grid, name, lambda c=code: self.app.set_ui_language(c), kind="primary" if code == current else "soft",
                         size=11, padx=6, pady=10, width=122).grid(row=i // 6, column=i % 6, pady=self.px(4), sticky="w")
        cols = tk.Frame(page, bg=ROOM)
        cols.pack(fill="x", pady=(gap, 0))
        cols.columnconfigure((0, 1), weight=1, uniform="c")
        card, body = self._card(cols, _("Kısayollar"), _("Başka bir uygulama öndeyken de çalışır."))
        card.grid(row=0, column=0, sticky="nsew", padx=(0, gap // 2))
        for action, meaning in HOTKEYS.items():
            row = tk.Frame(body, bg=PANEL)
            row.pack(fill="x", pady=self.px(3))
            combo = " + ".join(p.capitalize() for p in str(self.cfg.get(f"hotkeys.{action}") or "—").split("+"))
            self._text(row, combo, YELLOW, 9, True).pack(side="right", anchor="n")
            self._para(row, _(meaning), TEXT).pack(side="left", fill="x", expand=True)
        card, body = self._card(cols, _("Konuşulan dil"), _("Konuşulan dil karışıyorsa artırın; emin olunamayınca son dilde kalır."))
        card.grid(row=0, column=1, sticky="nsew", padx=(gap - gap // 2, 0))
        grid = tk.Frame(body, bg=PANEL)
        grid.pack(anchor="w")
        self._slider(grid, 0, "", "languages.detect_sensitivity", 0, 1, lambda v: _("%{}", round(v * 100)), lambda v: round(v, 2), width=270)

        card, body = self._card(page, _("Bu bilgisayar"))
        card.pack(fill="x", pady=(gap, 0))
        grid = tk.Frame(body, bg=PANEL)
        grid.pack(fill="x")
        grid.columnconfigure((1, 3), weight=1)
        self.perf = {}
        for i, key in enumerate(("İşlemci", "Ekran kartı", "Bellek", "Konuşma tanıma")):
            self._text(grid, _(key), MUTED).grid(row=i // 2, column=i % 2 * 2, sticky="nw", padx=(0, self.px(14)), pady=self.px(3))
            self.perf[key] = self._para(grid, "", TEXT)
            self.perf[key].grid(row=i // 2, column=i % 2 * 2 + 1, sticky="ew", pady=self.px(3))
        self._para(body, _("Tam ekran oyunlarda altyazı için kenarlıksız pencere modunu seçin."), size=9
                   ).pack(fill="x", pady=(self.px(8), 0))

    # ---------- canlı durum ----------
    def _tick(self) -> None:
        """Yalnızca görünen sayfayı günceller; simge durumunda neredeyse hiç iş yapmaz."""
        delay = 1000
        if self.root.state() != "iconic":
            audio = self.app.audio
            if self.page == "home" and audio:
                target = min(1, (audio.level * 6) ** .6)
                self._level += (target - self._level) * (.7 if target > self._level else .35)
                self.wave.push(self._level)
                delay = 60
            elif self.page == "home":
                delay = 200
                if self.wave.live:
                    self.wave.push(None)
            elif self.page == "settings":
                self._refresh_perf()
        self.root.after(delay, self._tick)

    def _refresh_perf(self) -> None:
        hw, size = self.app.hw, self.cfg.get("offline.model_size")
        model = self.app.engine_desc or (hw.recommended_model if size == "auto" else size)
        for key, text in (("İşlemci", _("{}, {} çekirdek", hw.cpu_name, hw.cpu_cores)), ("Ekran kartı", hw.gpu_name),
                          ("Bellek", _("{} GB, JeaxLiveSubtitles {} MB kullanıyor", round(hw.total_ram_mb / 1024), ram_usage_mb())),
                          ("Konuşma tanıma", _("{} modeli, {} işlemci çekirdeği", self.model_name(model), hw.threads))):
            self.perf[key].configure(text=text)

    def set_status(self, title: str, detail: str = "", *args, kind: str = "idle") -> None:
        """Metinler çevrilmemiş anahtardır; dil değişince yeniden çevrilebilsin diye saklanır."""
        new = (title, (detail, *args), kind)
        if self.status != new:
            self.status = new
            self._render_status()

    def set_latency(self, ms: int | None) -> None:
        self.latency = ms
        self._render_status()

    def _render_status(self) -> None:
        title, detail, kind = self.status
        self.status_label.configure(text=_(title), fg=TEXT if kind == "idle" else STATUS_COLORS[kind])
        self.detail_label.configure(text=_(*detail) if detail and detail[0] else
                                    (_("Bir video açın ve çeviriyi başlatın.") if kind == "idle" else ""))
        self.latency_label.configure(text="" if self.latency is None else _("{} sn gecikme", f"{self.latency / 1000:.1f}"))

    def set_capturing(self, on: bool) -> None:
        self.btn_start.set(_("Çeviriyi durdur") if on else _("Çeviriyi başlat"), kind="stop" if on else "primary")

    def set_moving(self, on: bool) -> None:
        self.btn_move.set(_("Taşımayı bitir") if on else _("Ekranda sürükle"), kind="primary" if on else "soft")

    def set_profile(self, name: str) -> None:
        self.seg_profile.select(name, notify=False)
        self.seg_profile.note(name)
