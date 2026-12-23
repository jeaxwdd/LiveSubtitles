"""Ses parçası -> yazı -> çeviri -> altyazı.

Tanıma tek worker'da, çeviri ayrı thread'lerde yürür: yavaş bir web isteği tanımayı bekletmez.
Sonuçlar sıra numarasıyla teslim edilir; geç kalan eski çeviri yeninin üstüne yazılmaz.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Optional

from .audio_capture import SR, Chunk
from .config import Config
from .engines import MODEL_STEPS, TranslationRouter, WhisperASR
from .hardware import HardwareProfile

KEEP = 90      # sn; durdurunca model bu kadar bellekte bekler
TAIL = " .,…-–"
SAME = {"nn": "no", "yue": "zh"}  # Whisper'ın ayrı saydığı diller; paketler ve altyazı listesi tek kod kullanır
WEB_GAP = 0.7  # sn; canlı önizlemede ücretsiz web servisini istek yağmuruna tutma


def _live(text: str) -> str:
    """Yarım cümlenin çevirisi: art arda yinelenen sözcükler ve sondaki noktalama atılır."""
    return re.sub(r"\b(\w.*?)(?:\s+\1\b)+", r"\1", text, flags=re.I).rstrip(TAIL) + "…"


def _bare(text: str) -> str:
    return re.sub(r"\W", "", text).casefold()


@dataclass
class CaptionEvent:
    primary: str
    secondary: str
    engine: str
    latency_ms: int      # son duyulan kelimeden altyazıya kadar
    translated: bool
    partial: bool = False  # cümle sürüyor, birazdan güncellenecek
    line: int = 0          # aynı cümlenin güncellemeleri aynı numarayı taşır


class _Session:
    """Bir başlat-durdur aralığı. Durdurulunca geç gelen hiçbir sonuç dışarı çıkmaz."""

    def __init__(self):
        self.cv = threading.Condition()
        self.finals: deque[Chunk] = deque(maxlen=3)  # geride kalınırsa en eskisi düşer
        self.live: Optional[Chunk] = None            # yalnızca en yenisi
        self.pause: Optional[Chunk] = None
        self.exact = (-1, -1)                        # doğru modelin yazdığı son sesin anahtarı
        self.lock = threading.Lock()
        self.stopped = False
        self.seq = 0
        self.delivered: dict[int, int] = {}          # satır -> ekrana giden son sıra no
        self.live_jobs = 0
        self.last_text = ()
        self.carry = None  # süre dolunca ortadan kesilen cümlenin ilk yarısı: (parça no, satır, metin, dil)
        self.closed = -1   # yazıya dökülen son biten parça
        self.before = (0.0, "", "")  # son cümle: (zaman, metin, dil)


class Pipeline:
    """Ayarlar her parçada cfg'den okunur; değişiklikler anında etkili olur.

    on_state(durum, ayrıntı): "loading" | "downloading" | "ready" | "slower" | "offline" (model indirilemedi) | "error"
    Geri çağrımlar arka plan thread'lerinden gelir.
    """

    def __init__(self, cfg: Config, hw: HardwareProfile, on_caption: Callable[[CaptionEvent], None],
                 on_state: Callable[[str, str], None], asr_factory=WhisperASR):
        self.cfg, self.hw = cfg, hw
        self.on_caption, self.on_state = on_caption, on_state
        self.router = TranslationRouter(cfg.get("mode", "auto"))
        self._asr_factory = asr_factory
        self._auto_size = "auto"  # yavaş bilgisayarda otomatik küçülür
        self._larger: Optional[str] = None  # küçülmeden önceki boyut; küçük model alınamazsa ona dönülür
        self._may_shrink = True
        self._s: Optional[_Session] = None
        self._loading = threading.Lock()    # hızlı durdur-başlat aynı modeli iki kez yüklemesin
        self._cool: Optional[threading.Timer] = None
        self._warm: Optional[tuple] = None  # (boyut, asr): yeniden başlatınca model beklenmesin

    # ---------- kontrol ----------
    def start(self) -> None:
        if self._s is None:
            if self._cool:
                self._cool.cancel()
            self._s = _Session()
            threading.Thread(target=self._worker, args=(self._s,), daemon=True, name="pipeline").start()

    def stop(self) -> None:
        """Beklemez: worker elindeki parçayı bitirip kapanır; model kısa süre sonra bellekten bırakılır."""
        if s := self._s:
            self._s = None
            with s.cv:
                s.stopped = True
                s.cv.notify_all()

    def _release(self) -> None:
        if self._s is None:
            self._warm = None
            self.router.local.unload()

    def push(self, chunk: Chunk) -> None:
        s = self._s
        if s is None or (chunk.kind == "live" and not self.cfg.get("languages.live_preview", True)):
            return
        with s.cv:
            if chunk.kind == "final":
                s.finals.append(chunk)
                s.pause = s.live = None
            else:
                s.live = chunk
                s.pause = chunk if chunk.kind == "pause" else None
            s.cv.notify_all()

    # ---------- tanıma ----------
    def _wanted_size(self) -> str:
        size = self.cfg.get("offline.model_size", "auto")
        return self._auto_size if size == "auto" else size

    def _next(self, s: _Session, due: float, job: str) -> Optional[Chunk]:
        """Sıradaki iş. Süren cümle `due`'dan önce işlenmez.

        job: "all" tek model her şeyi yapar | "exact" doğru model: biten cümle, duraklama | "draft" hızlı model: önizleme.
        """
        with s.cv:
            end = time.monotonic() + 0.5
            while not s.stopped:
                now = time.monotonic()
                if job != "draft":
                    if s.finals:
                        return s.finals.popleft()
                    if s.pause:
                        chunk, s.pause = s.pause, None
                        if job == "all":
                            s.live = None
                        return chunk
                if job != "exact" and s.live and (s.live.kind == "pause" or (now >= due and s.live_jobs < 2)):
                    chunk, s.live = s.live, None
                    return chunk
                if now >= end:
                    return None
                s.cv.wait(max(0.01, min(end, due if job != "exact" and s.live and due > now else end) - now))
        return None

    def _transcribe(self, asr, chunk: Chunk, live: bool, before=(0.0, "", "")) -> tuple[str, str]:
        source = self.cfg.get("languages.source", "auto")
        fresh = time.monotonic() - before[0] < 20  # eski konuşma yeni videoyu etkilemesin
        text, lang = asr.transcribe(chunk.pcm, None if source == "auto" else source,
                                    float(self.cfg.get("languages.detect_sensitivity", 0.55)), live=live, before=before[1:] if fresh else ("", ""))
        return text, SAME.get(lang, lang)

    def _due(self, t0: float, src: str, share: int) -> float:
        """Sonraki önizleme zamanı: işlemcinin en çok 1/share'ini kullan, web servisini yorma."""
        local = self.router.is_local(src, self.cfg.get("languages.primary"), live=True)
        return t0 + max(0.2 if local else WEB_GAP, share * (time.monotonic() - t0))

    def _drafter(self, s: _Session, jobs, seconds) -> None:
        """İki model varken hızlı olanı: doğru model çalışırken beklemeden taslak yazar."""
        due = 0.0
        while not s.stopped:
            asr = (self._warm or (None, None))[1]
            if not getattr(asr, "tiered", False):
                time.sleep(0.2)
                continue
            if (chunk := self._next(s, due, "draft")) is None:
                continue
            try:
                t0 = time.monotonic()
                text, src = self._transcribe(asr, chunk, live=True)
                due = self._due(t0, src, 1)
                if chunk.key > (s.exact[0], s.exact[1] + 1):  # doğru model bu sesi çoktan yazdıysa taslak gereksiz
                    self._submit(s, chunk, text, src, True, jobs, seconds)
            except Exception as e:
                print(f"[draft] {type(e).__name__}: {e}")

    def _relay(self, kind: str, detail: str = "") -> None:
        if self._s:
            self.on_state(kind, detail)

    def _worker(self, s: _Session) -> None:
        asr, loaded, slow, due = None, None, 0, 0.0
        heard = (None, "", "")  # (anahtar, metin, dil): duraklamada tanınan cümle bitince yeniden tanınmaz

        def state(kind, detail=""):
            if not s.stopped:
                self.on_state(kind, detail)

        with ThreadPoolExecutor(4, "translate") as jobs, ThreadPoolExecutor(4, "second") as seconds:
            threading.Thread(target=self._drafter, args=(s, jobs, seconds), daemon=True, name="draft").start()
            jobs.submit(self.router.warm_up, self.cfg.get("languages.source"), self.cfg.get("languages.primary"))
            while not s.stopped:
                try:
                    want = self._wanted_size()
                    if asr is None or loaded != want:
                        state("loading")
                        with self._loading:
                            if s.stopped:
                                break
                            warm, self._warm, asr = self._warm, None, None  # eskisini önce bırak: iki model RAM'de durmasın
                            if warm and warm[0] == want and (want != "turbo" or warm[1].size == want):  # turbo düşmüşse yeniden dene
                                asr = warm[1]
                            warm = None
                            asr = asr or self._asr_factory(self.hw, want, self.cfg.get("offline.compute_device", "auto"), self._relay)
                            self._warm = (want, asr)
                        loaded, slow, self._larger = want, 0, None
                        state("ready", asr.size)
                    tiered = getattr(asr, "tiered", False)
                    if (chunk := self._next(s, due, "exact" if tiered else "all")) is None:
                        continue
                    t0, live = time.monotonic(), chunk.kind == "live"
                    # Duraklamadan sonraki tek blokluk ses (nefes, tık) cümleyi yeniden yazdırmaya değmez.
                    if chunk.key == heard[0] or chunk.kind == "final" and s.exact == heard[0] and chunk.key == (heard[0][0], heard[0][1] + 1):
                        _key, text, src = heard
                    else:
                        # Arkada bekleyen cümle varsa bunu hızlı model yazsın: geç kalıp cümle atlamaktan iyidir.
                        text, src = self._transcribe(asr, chunk, live or (tiered and bool(s.finals)), s.before)
                        if chunk.key[0] == (heard[0] or (-1,))[0] and _bare(text) == _bare(heard[1]) and text[-1:] not in ".!?":
                            text = heard[1]  # aynı sözlerin noktasız yazımı öncekinin yerine geçmesin
                        # Önizleme dili tahmin eder ve boş dönebilir: cümlenin son hâli yerine geçmesin.
                        heard = (None if live else chunk.key, text, src)
                        due = self._due(t0, src, 3)
                        if chunk.kind == "final":
                            slow = slow + 1 if time.monotonic() - t0 > len(chunk.pcm) / SR else 0
                    if not live:
                        s.exact = chunk.key
                        if chunk.kind == "final" and text:
                            s.before = (time.monotonic(), text, src)
                    self._submit(s, chunk, text, src, live, jobs, seconds)
                    # Üst üste 3 cümle gerçek zamandan yavaşsa otomatik modda bir küçük modele in.
                    if slow >= 3 and self._may_shrink and self.cfg.get("offline.model_size", "auto") == "auto" and asr.size != "tiny":
                        self._larger, self._auto_size = self._auto_size, MODEL_STEPS[MODEL_STEPS.index(asr.size) - 1]
                        state("slower", self._auto_size)
                except Exception as e:
                    print(f"[pipeline] {type(e).__name__}: {e}")
                    if asr is None and self._larger:  # küçük model indirilemedi (internet yok): yavaş altyazı hiç olmamasından iyidir
                        self._auto_size, self._larger, self._may_shrink = self._larger, None, False
                        continue
                    state("offline") if isinstance(e, ConnectionError) else state("error", str(e) or type(e).__name__)
                    if asr is None:
                        with s.cv:  # model alınamadı (internet yok?): bekle, yeniden dene
                            s.cv.wait_for(lambda: s.stopped, 10)
        if self._s is None:
            self._cool = threading.Timer(KEEP, self._release)
            self._cool.daemon = True
            self._cool.start()

    # ---------- çeviri ----------
    def _submit(self, s: _Session, chunk: Chunk, text: str, src: str, draft: bool, jobs, seconds) -> None:
        live = chunk.kind == "live"
        if live:
            text = text.rstrip(TAIL)
            if text.isascii() and len(text) < 8:
                return  # tek sözcükten çıkan çeviri çoğu zaman yanlış; bir sonraki önizlemeyi bekle
        with s.lock:
            no, own, c = chunk.key[0], text, s.carry
            if chunk.kind == "final":
                s.closed, s.carry = no, None
            elif chunk.line < no and s.closed < no - 1:
                return  # cümlenin ilk yarısı daha yazılıyor; satır ona göre belli olacak
            if s.stopped or not text:
                return
            line = no
            if c and c[0] == no - 1 and c[3] == src:
                line, text = c[1], f"{c[2]} {text}"  # cümlenin iki yarısını birlikte çevir: anlam bütün kalır
            if chunk.unfinished and not re.search(r"(?<!\.\.)[.!?。！？]$", own):  # tam bitmiş cümle sonrakine eklenmez
                s.carry = (no, line, own, src)
            if s.last_text in ((line, text, src, draft), (line, text, src, False)):
                return  # aynı metin zaten ekranda
            s.last_text = (line, text, src, draft)
            s.seq += 1
            seq = s.seq
        with s.cv:
            s.live_jobs += draft
        jobs.submit(self._translate, s, seq, chunk, line, text, src, draft, seconds)

    def _translate(self, s: _Session, seq: int, chunk: Chunk, line: int, text: str, src: str, draft: bool, seconds) -> None:
        try:
            primary, secondary = self.cfg.get("languages.primary"), self.cfg.get("languages.secondary")
            second = None
            if self.cfg.get("languages.dual_caption", True) and secondary != primary:
                second = seconds.submit(self.router.translate, text, src, secondary, draft)
            first = self.router.translate(text, src, primary, draft)
            second = second.result() if second else None
            shape = _live if chunk.kind == "live" else str
            event = CaptionEvent(
                primary=shape(first[0] if first else text), secondary=shape(second[0]) if second else "",
                engine=(first and first[1]) or (second and second[1]) or "Whisper",
                latency_ms=int((time.monotonic() - chunk.heard_at) * 1000), translated=first is not None, partial=draft, line=line)
            with s.cv:
                late = draft and line < max(s.delivered, default=0)  # sonraki cümle ekranda: önceki yalnızca son hâliyle gelsin
                if s.stopped or seq < s.delivered.get(line, 0) or late or (draft and first is None):
                    return
                s.delivered[line] = seq
                self.on_caption(event)
        except Exception as e:
            print(f"[translate] {type(e).__name__}")
        finally:
            if draft:
                with s.cv:
                    s.live_jobs -= 1
                    s.cv.notify_all()
