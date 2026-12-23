"""JeaxLive giriş noktası: ses -> pipeline -> altyazı penceresi + panel + kısayollar."""
from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback

from .audio_capture import AudioCapture, Segmenter
from .config import APP_DIR, Config, LanguageCatalog, asset
from .engines import fetch
from .hardware import detect, set_working
from .hotkeys import HotkeyService
from .i18n import _, set_language, system_language
from .overlay import DualSubtitleOverlay
from .pipeline import CaptionEvent, Pipeline
from .ui import PROFILES, MainWindow

MOVE_HINT = "Sürükleyin, kenarından genişletin. Bitirmek için çift tıklayın."
NO_MODEL = "Konuşma tanıma modeli indirilemedi. İnterneti denetleyin; yeniden denenecek."
MUTEX = "JeaxLive-SingleInstance"  # kurulum sihirbazı da bunu denetler


class JeaxLiveApp:
    def __init__(self):
        self.cfg = Config.load()
        set_language(self.cfg.get("ui_language", "auto"))
        self.catalog = LanguageCatalog()
        if self.cfg.get("languages.primary") == "auto":  # ilk açılış: Windows'un diline çevir
            lang = system_language()
            self.cfg.update({"languages.primary": lang if lang in self.catalog.subtitle_languages else "en"})
        self.hw = detect()
        self.icon_path = asset("icon.ico")
        self.audio: AudioCapture | None = None
        self.overlay: DualSubtitleOverlay | None = None
        self.engine_desc = ""
        self._audio_name = ""
        self._session = 0  # durdurulan oturumdan geç gelen olayları ayıklar
        self._inbox: queue.SimpleQueue = queue.SimpleQueue()

        self.root = tk.Tk()
        self.root.attributes("-alpha", 0.0)  # kurulurken yarım pencere görünmesin
        scale = self.root.winfo_fpixels("1i") / 96
        self.pipeline = Pipeline(self.cfg, self.hw, on_caption=self._session_cb(self._on_caption),
                                 on_state=self._session_cb(self._on_state))
        self.overlay = DualSubtitleOverlay(self.cfg, self.root, scale, _(MOVE_HINT), on_done=self.toggle_move)
        # Küçük ekran + yüksek ölçek (ör. 1366x768, %125): panel sığacak kadar küçülür.
        ui_scale = min(scale, (self.root.winfo_screenheight() - 90) / 690, (self.root.winfo_screenwidth() - 40) / 1040)
        self.root.tk.call("tk", "scaling", ui_scale * 96 / 72)
        self.ui = MainWindow(self, self.root, ui_scale)
        self.overlay.on_change = self.ui.overlay_changed
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.hotkeys = HotkeyService(
            {self.cfg.get(f"hotkeys.{name}"): (lambda f=fn: self.post(f)) for name, fn in (
                ("toggle_start", self.toggle_capture), ("toggle_overlay", lambda: self.set_overlay_visible(not self.overlay.visible)),
                ("toggle_dual", lambda: self.set_dual(not self.cfg.get("languages.dual_caption"))), ("cycle_profile", self._cycle_profile),
                ("reset_position", self.reset_overlay))},
            on_failed=lambda c: self.post(self.ui.set_status, "Kısayol çalışmıyor", "Başka bir uygulama kullanıyor: {}", ", ".join(c), kind="error"))
        self.hotkeys.start()
        self.root.update_idletasks()
        self.root.attributes("-alpha", 1.0)
        self._drain()

    # ---------- thread köprüsü ----------
    def post(self, fn, *args, **kw) -> None:
        """Her thread'den güvenli. Tk'ye başka thread'den dokunmak kilitlenmeye yol açıyordu."""
        self._inbox.put((fn, args, kw))

    def _drain(self) -> None:
        while True:
            try:
                fn, args, kw = self._inbox.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args, **kw)
            except Exception:
                traceback.print_exc()
        self.root.after(15 if self.capturing else 40, self._drain)  # dinlerken altyazı bekletilmesin

    def _session_cb(self, fn):
        def deliver(session, *args):
            if session == self._session and self.capturing:
                fn(*args)
        return lambda *args: self.post(deliver, self._session, *args)

    # ---------- olaylar (UI thread) ----------
    def _on_caption(self, ev: CaptionEvent) -> None:
        now = time.monotonic()
        if ev.line < self._line:  # yeni cümle başladıktan sonra kesinleşen önceki cümle: üst satırda düzelt
            if ev.line > self._prev or (ev.line == self._prev and self._above):
                self._prev = ev.line
                self._above = ev.primary + "\n"
                self.overlay.show_caption(self._above + self._current[0], self._current[1])
            return
        if ev.line != self._line:  # yeni cümle: önceki daha okunamadıysa üstte kalsın (hızlı karşılıklı konuşma)
            text, shown = self._final
            self._above = text + "\n" if text and now - shown < 1.2 + .05 * len(text) else ""
            self._prev, self._line, self._final = self._line, ev.line, ("", 0)
        self._final = (ev.primary, now)
        self._current = (ev.primary, ev.secondary)
        self.overlay.show_caption(self._above + ev.primary, ev.secondary)
        if ev.partial:
            return
        self.ui.set_latency(ev.latency_ms)
        if ev.translated:
            self._show_listening(ev.engine)
        else:
            self.ui.set_status("Çeviri yapılamadı", "Konuşma çevrilmeden gösteriliyor. İnterneti denetleyin veya Modeller sayfasından "
                               "dil paketi kurun.", kind="error")

    def _on_state(self, state: str, detail: str) -> None:
        if state == "ready":
            self.engine_desc = detail
            self._show_listening()
        elif state == "slower":
            self.engine_desc = detail
            self.ui.set_status("Model değişiyor", "Bilgisayar yetişemedi, daha hızlı modele geçiliyor: {}", self.ui.model_name(detail), kind="busy")
        elif state == "offline":
            self.engine_desc = detail
            self.ui.set_status("Bir sorun oluştu", NO_MODEL, kind="error")
        elif state == "error":
            self.ui.set_status("Bir sorun oluştu", "Yeniden denenecek. Ayrıntı: {}", detail[:160], kind="error")
        else:
            self.engine_desc = ""
            self.ui.set_status("Hazırlanıyor", *{"loading": ("Konuşma tanıma modeli açılıyor.",),
                               "downloading": ("Konuşma tanıma modeli indiriliyor: %{}. Bu yalnızca ilk seferde olur.", detail)}[state], kind="busy")
        self.ui.set_model_status({"downloading": _("Model indiriliyor: %{}", detail), "offline": _(NO_MODEL)}.get(state, ""))

    def _on_source(self, name: str) -> None:
        self._audio_name = name
        self._show_listening()

    def _show_listening(self, translator: str = "") -> None:
        if self._audio_name and self.engine_desc:
            if translator:
                self.ui.set_status("Çeviriyor", "{} dinleniyor, çeviri: {}", self._audio_name, translator, kind="live")
            else:
                self.ui.set_status("Dinliyor", "{} dinleniyor. Konuşma başlayınca altyazı çıkar.", self._audio_name, kind="live")

    # ---------- kontroller ----------
    @property
    def capturing(self) -> bool:
        return self.audio is not None

    def toggle_capture(self) -> None:
        self.stop_capture() if self.capturing else self.start_capture()

    def start_capture(self) -> None:
        self._session += 1
        self._audio_name = self.engine_desc = ""
        self._line = self._prev = -1  # ekrandaki satır ve ondan önceki
        self._final, self._above = ("", 0), ""
        seg = Segmenter(**self._profile())
        self.audio = AudioCapture(
            seg, self.cfg.get("audio.device") == "default-loopback", on_chunk=self.pipeline.push,
            on_source=self._session_cb(self._on_source),
            on_error=self._session_cb(lambda m: self.ui.set_status("Ses alınamıyor", "Ses çıkış aygıtını denetleyin; yeniden deneniyor. Ayrıntı: {}", m[:160], kind="error")))
        self.ui.set_status("Hazırlanıyor", "Ses aygıtına bağlanılıyor.", kind="busy")
        set_working(True)
        self.pipeline.start()
        self.audio.start()
        self.ui.set_capturing(True)

    def stop_capture(self) -> None:
        if not self.audio:
            return
        audio, self.audio = self.audio, None
        self.pipeline.stop()
        audio.stop()
        set_working(False)
        self.engine_desc = ""
        self.overlay.clear()
        self.ui.set_capturing(False)
        self.ui.set_latency(None)
        self.ui.set_status("Hazır")

    def set_overlay_visible(self, on: bool) -> None:
        self.overlay.set_visible(on)
        self.ui.sw_visible.set(on)

    def set_dual(self, on: bool) -> None:
        self.cfg.save_user(**{"languages.dual_caption": on})
        self.ui.sw_dual.set(on)
        self.ui.redraw_stages()

    # ---------- altyazının yeri ve görünümü ----------
    def toggle_move(self) -> None:
        self.overlay.set_moving(not self.overlay.moving)
        self.ui.set_moving(self.overlay.moving)
        self.ui.sw_visible.set(self.overlay.visible)

    def sample_text(self) -> tuple[str, str]:
        dual = self.cfg.get("languages.dual_caption", True)
        return _("Altyazı burada görünür"), _("İkinci dil bu satırda") if dual else ""

    def preview(self) -> None:
        """Ayarı gerçek ekranda birkaç saniye göster (o an altyazı varsa ona dokunma)."""
        if not self.overlay.text[0]:
            self.overlay.show_caption(*self.sample_text())

    def restyle(self) -> None:
        self.overlay.apply_style()
        self.preview()
        self.overlay.refresh()

    def set_look(self, key: str, value) -> None:
        self.cfg.save_user(**{f"overlay.{key}": value})
        self.restyle()

    def place_overlay(self, where: str) -> None:
        self.preview()  # önce çizilsin: "Ortala" kutunun gerçek yüksekliğini kullanır
        self.overlay.preset(where)

    def reset_overlay(self) -> None:
        self.overlay.reset_position()
        self.preview()

    def set_mode(self, mode: str) -> None:
        self.cfg.save_user(mode=mode)
        self.pipeline.router.mode = mode
        self._warm_up()

    def _warm_up(self) -> None:
        """Dinlerken dil/mod değişirse ilk altyazı model yüklemesini beklemesin."""
        if self.capturing:
            threading.Thread(target=self.pipeline.router.warm_up, daemon=True,
                             args=(self.cfg.get("languages.source"), self.cfg.get("languages.primary"))).start()

    def _profile(self) -> dict:
        profiles = self.cfg.get("profiles")
        p = profiles.get(self.cfg.get("profile")) or profiles["movie"]
        return {k: int(p[k]) for k in ("silence_ms", "soft_ms", "max_ms")}

    def apply_profile(self, name: str) -> None:
        self.cfg.save_user(profile=name)
        if self.audio:
            for k, v in self._profile().items():
                setattr(self.audio.segmenter, k, v)

    def _cycle_profile(self) -> None:
        names = list(PROFILES)
        cur = self.cfg.get("profile")
        name = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
        self.apply_profile(name)
        self.ui.set_profile(name)

    # ---------- diller ve modeller ----------
    def set_ui_language(self, lang: str) -> None:
        self.cfg.save_user(ui_language=lang)
        set_language(lang)
        self.overlay.move_hint = _(MOVE_HINT)
        self.root.after_idle(self.ui.build)  # tıklama olayı bitsin, sonra yeniden kur

    def set_language(self, path: str, lang: str) -> None:
        self.cfg.save_user(**{path: lang})
        self._warm_up()

    def swap_languages(self) -> None:
        a, b = "languages.primary", "languages.secondary"
        self.cfg.save_user(**{a: self.cfg.get(b), b: self.cfg.get(a)})
        for path in (a, b):
            self.ui.lang_pickers[path].set(self.cfg.get(path))
        self._warm_up()

    def set_model(self, size: str) -> None:
        """Çalışırken seçilirse worker bir sonraki turda modeli değiştirir; dururken önden indirilir."""
        self.cfg.save_user(**{"offline.model_size": size})
        self.ui.mark_model(size)
        if self.capturing:
            return
        real = self.hw.recommended_model if size == "auto" else size

        def work():
            try:
                fetch(real, self.hw.device, lambda pct: self.post(self.ui.set_model_status, _("Model indiriliyor: %{}", pct)))
                self.post(self.ui.set_model_status, _("Model hazır: {}", self.ui.model_name(real)))
            except ConnectionError:
                self.post(self.ui.set_model_status, _(NO_MODEL))
            except Exception as e:
                self.post(self.ui.set_model_status, _("Model indirilemedi: {}", str(e)[:200]))
        threading.Thread(target=work, daemon=True).start()

    def install_pack(self, src: str, dst: str) -> None:
        if src == dst:
            self.ui.set_pack_status(_("Aynı iki dil seçili. Farklı diller seçin."))
            return
        self.ui.set_pack_status(_("Paket indiriliyor: %{}", 0), busy=True)

        def work():
            try:
                self.pipeline.router.local.install(
                    src, dst, lambda pct: self.post(self.ui.set_pack_status, _("Paket indiriliyor: %{}", pct), busy=True))
                text = _("Paket hazır: {}", f"{src} → {dst}")
            except LookupError as e:
                text = _("Bu dil çifti için paket yok: {}", e)
            except ConnectionError:
                text = _("Paket indirilemedi. İnterneti denetleyip yeniden deneyin.")
            except Exception as e:
                text = _("Paket indirilemedi: {}", str(e)[:200])
            self.post(self.ui.set_pack_status, text)
        threading.Thread(target=work, daemon=True).start()

    def remove_pack(self, src: str, dst: str) -> None:
        try:
            self.pipeline.router.local.remove(src, dst)
        except OSError as e:
            print(f"[packs] {e}")
        self.ui.refresh_packs()

    # ---------- ömür ----------
    def close(self) -> None:
        self.stop_capture()
        self.hotkeys.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def _setup_process() -> bool:
    """False: uygulama zaten açık."""
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _setup_process.mutex = k32.CreateMutexW(None, False, MUTEX)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    if sys.stdout is None or sys.stderr is None:  # pencereli EXE'de konsol yok
        log = open(APP_DIR / "jeaxlive.log", "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # yüksek DPI ekranlarda net yazı
    except (AttributeError, OSError):
        pass
    set_working(False)
    return True


def main() -> None:
    if not _setup_process():
        set_language(Config.load().get("ui_language", "auto"))
        ctypes.windll.user32.MessageBoxW(None, _("JeaxLiveSubtitles zaten açık."), "JeaxLiveSubtitles", 0x40)
        return
    JeaxLiveApp().run()
    sys.stdout.flush()
    os._exit(0)  # ayarlar yazıldı; süren bir indirme/çözümleme kapanışı bekletmesin


if __name__ == "__main__":
    main()
