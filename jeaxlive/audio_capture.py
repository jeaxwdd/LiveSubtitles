"""Sistem sesini (WASAPI loopback) yakalar ve konuşma parçalarına böler."""
from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

SR = 16000
BLOCK_MS = 100
BLOCK = SR * BLOCK_MS // 1000
SPEECH = 0.4  # konuşma olasılığı eşiği
FIRST_MS, STEP_MS = 500, 100  # süren cümle ilk kez bu kadar sesten sonra, ardından bu aralıkla önizlenir


@dataclass
class Chunk:
    """kind: "live" cümle sürüyor | "pause" konuşmacı durakladı, cümle bitmiş olabilir | "final" cümle bitti."""
    pcm: np.ndarray
    kind: str
    key: tuple          # (cümle no, son sesli blok): aynı anahtar aynı konuşmayı taşır
    heard_at: float     # son sesli bloğun duyulduğu an
    line: int = 0             # cümlenin ilk parçasının numarası: ortadan kesilenin devamında `key[0]`dan küçüktür
    unfinished: bool = False  # konuşmacı susmadan, süre dolduğu için kesildi


class Segmenter:
    """100 ms'lik bloklar alır, işlenmeye değer bir parça oluşunca döndürür. `active`: blokta konuşma var.

    - Kısa cümlede `silence_ms` sessizlik beklenir; `soft_ms` aşılınca 200 ms'lik nefes arası yeter.
    - Hiç susulmazsa (müzik, hızlı konuşma) `max_ms`'de, son 1 saniyenin en sessiz yerinden kesilir.
    """

    def __init__(self, silence_ms: int, soft_ms: int, max_ms: int):
        self.silence_ms, self.soft_ms, self.max_ms = silence_ms, soft_ms, max_ms
        self._pre: deque = deque(maxlen=3)
        self._parts: list[tuple[np.ndarray, float, bool]] = []
        self._silent = 0
        self._no = self._line = 0
        self._next_live = FIRST_MS

    def feed(self, block: np.ndarray, level: float, active: bool) -> Optional[Chunk]:
        if not self._parts:
            if not active:
                self._pre.append((block, level, False))
                return None
            self._parts = list(self._pre)  # ilk hece kesilmesin
            self._pre.clear()
        self._parts.append((block, level, active))
        self._silent = 0 if active else self._silent + BLOCK_MS
        n = len(self._parts)
        duration = n * BLOCK_MS
        need = self.silence_ms if duration < self.soft_ms else min(200, self.silence_ms)
        if self._silent >= need:
            return self._cut(n)
        if duration >= self.max_ms:
            tail = [p[1] for p in self._parts[-10:]]
            return self._cut(n - len(tail) + int(np.argmin(tail)) + 1, unfinished=True)
        if self._silent == BLOCK_MS:
            return self._chunk(n, "pause")  # sessizliğin dolmasını bekleme, sonucu şimdiden hazırla
        if active and duration >= self._next_live:
            self._next_live = duration + STEP_MS
            return self._chunk(n, "live")
        return None

    def _chunk(self, n: int, kind: str) -> Optional[Chunk]:
        voiced = [i for i in range(n) if self._parts[i][2]]
        if len(voiced) * BLOCK_MS < 300:
            return None  # tık/bildirim sesi
        behind = (len(self._parts) - 1 - voiced[-1]) * BLOCK_MS / 1000
        return Chunk(np.concatenate([p[0] for p in self._parts[:n]]), kind, (self._no, voiced[-1]), time.monotonic() - behind, self._line)

    def _cut(self, n: int, unfinished=False) -> Optional[Chunk]:
        if chunk := self._chunk(n, "final"):
            chunk.unfinished = unfinished
        self._parts = self._parts[n:]
        self._silent, self._next_live = 0, FIRST_MS
        self._no += 1
        self._line = self._line if unfinished else self._no
        return chunk


class SpeechDetector:
    """Blokta konuşma var mı (Silero, ~2 ms).

    Sabit ses düzeyi eşiği müzik altında hiç duraklama bulamıyor, cümleleri ortadan kesiyordu; kısık videoyu da kaçırıyordu.
    """

    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self._model, self._recent = get_vad_model(), np.zeros(SR, np.float32)

    def __call__(self, block: np.ndarray, level: float) -> bool:
        self._recent = np.concatenate([self._recent[len(block):], block])
        if level < 1e-4:
            return False
        return bool(self._model(self._recent[-(SR // 512 * 512):].copy())[-3:].max() > SPEECH)  # model verilen diziyi değiştiriyor


class AudioCapture:
    """Yakalama thread'i. Aygıt kopar veya varsayılan çıkış değişirse kendiliğinden yeniden bağlanır.

    Geri çağrımlar yakalama thread'inden gelir.
    """

    def __init__(self, segmenter: Segmenter, loopback: bool, on_chunk: Callable[[Chunk], None],
                 on_source: Callable[[str], None], on_error: Callable[[str], None]):
        self.segmenter = segmenter
        self.loopback = loopback
        self.on_chunk, self.on_source, self.on_error = on_chunk, on_source, on_error
        self.level = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="audio")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentThread.restype = ctypes.c_void_p
        k32.SetThreadPriority(ctypes.c_void_p(k32.GetCurrentThread()), 2)  # ses kaçmasın
        while not self._stop.is_set():
            try:
                self._record()
            except Exception as e:
                self.level = 0.0
                if not self._stop.is_set():
                    self.on_error(str(e) or type(e).__name__)
                    self._stop.wait(2)

    def _device(self, sc):
        return sc.default_speaker() if self.loopback else sc.default_microphone()

    def _record(self) -> None:
        # Sıra önemli: soundcard ilk import'ta COM'u kendisi başlatır ve zaten başlatılmışsa hata verir.
        # Sonraki oturumlarda import yeni thread'i başlatmaz, onu biz yaparız.
        import soundcard as sc
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        speech = SpeechDetector()
        dev = self._device(sc)
        mic = sc.get_microphone(dev.id, include_loopback=True) if self.loopback else dev
        # Windows 16 kHz mono'ya kendisi (filtreli) dönüştürür; 2 sn tampon takılmaları karşılar.
        with mic.recorder(samplerate=SR, channels=1, blocksize=SR * 2) as rec:
            self.on_source(dev.name)
            blocks, late = 0, False
            # soundcard'ın 1 ms'lik beklemesi yerine uyu; tamponda ses birikmişse uyumadan yetiş.
            while not self._stop.wait(0 if late else BLOCK_MS / 1000 * 0.9):
                t0 = time.perf_counter()
                block = rec.record(numframes=BLOCK)[:, 0]
                late = time.perf_counter() - t0 < .001
                self.level = float(np.sqrt(np.mean(block * block)))
                if chunk := self.segmenter.feed(block, self.level, speech(block, self.level)):
                    self.on_chunk(chunk)
                blocks += 1
                if blocks % 20 == 0 and self._device(sc).id != dev.id:
                    return  # kulaklık takıldı/çıkarıldı: yeni aygıtla devam
