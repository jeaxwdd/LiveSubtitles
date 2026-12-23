"""Konuşma tanıma (faster-whisper) ve çeviri (yerel Argos modelleri / ücretsiz web servisleri)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .config import APP_DIR
from .hardware import HardwareProfile, cpu_model

PACKS_DIR = APP_DIR / "packs"
# Argos'tan belirgin iyi (Google'a yakın) ve ~0,1 sn'lik modeller: Helsinki-NLP opus-mt-tc-big, CTranslate2 biçiminde.
OPUS = {("en", "tr"): "4729dd2c625df6a5782d0a2225a36b14d52925b0", ("tr", "en"): "22e01c5dbf6da0e9ac7f49ec4a25266ff28effe6"}
ARGOS_INDEX = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
_HEADERS = {"User-Agent": "JeaxLive"}
MIN_FRAMES = 1000
_busy: defaultdict = defaultdict(threading.Lock)  # aynı dosyayı iki indirme birden yazmasın; farklı olanlar birbirini beklemesin
MODEL_STEPS = ["tiny", "base", "small", "medium"]


def _open(url: str, timeout: float, **headers: str):
    return urllib.request.urlopen(urllib.request.Request(url, headers={**_HEADERS, **headers}), timeout=timeout)


# ---------------------------------------------------------------- ASR
REPOS = {**{size: f"Systran/faster-whisper-{size}" for size in MODEL_STEPS}, "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo"}
ENCODER = APP_DIR / "models" / "turbo-encoder-10s.onnx"
ENCODER_FRAMES = 1000  # 10 sn
# Alfabesi tek jetona sığmayan dillerde sözcük tekrarı yasağı düzgün metni de bozar.
_MULTIBYTE = {"zh", "ja", "ko", "th", "hi", "bn", "ta", "te", "ar", "fa", "ur", "he", "ru", "uk", "bg", "sr", "el"}


def _disk_error(e: Exception) -> bool:
    """Disk dolu, izin yok gibi: yeniden denemek işe yaramaz, kendi mesajı da "interneti denetleyin"den açıklayıcıdır."""
    return isinstance(e, OSError) and not isinstance(e, ssl.SSLError) and 0 < (e.errno or 0) < 10000  # 10000+: ağ hataları


@contextmanager
def _online():
    """Bağlantı hatasını ConnectionError yapar: kullanıcı kütüphanenin iç mesajını değil "interneti denetleyin"i görsün."""
    try:
        yield
    except LookupError:
        raise
    except Exception as e:
        if _disk_error(e):
            raise
        raise ConnectionError(str(e)) from e


def _fetch(url: str, dst: Path, on_progress: Callable[[int], None] = lambda pct: None, sha256: str = "") -> None:
    """Dosyayı indirir. Kesilirse inen kısım `.part` olarak kalır ve sonraki deneme oradan sürer; adres hep aynı dosyayı vermeli.

    huggingface_hub yarım dosyayı atıp baştan başlıyor, uygulama o sırada kapatılırsa da diskte unutuyordu (1,6 GB'a kadar).
    """
    part, tries = dst.with_name(dst.name + ".part"), 5
    while True:
        try:
            start = max(0, part.stat().st_size - 1) if part.exists() else 0  # tamamı inmişse de sunucuya geçerli bir aralık sor
            with _open(url, 30, Range=f"bytes={start}-") as r, open(part, "r+b" if start and r.status == 206 else "wb") as f:
                done = f.seek(start if r.status == 206 else 0)
                total, shown = done + int(r.headers.get("Content-Length") or 0), -1
                while chunk := r.read(1 << 18):
                    f.write(chunk)
                    done, tries = done + len(chunk), 5
                    if total and (pct := done * 100 // total) != shown:
                        on_progress(shown := pct)
            if done >= total:
                break
            raise ConnectionError("indirme yarım kaldı")
        except urllib.error.HTTPError as e:
            if e.code == 416:  # yarım dosya sunucudakiyle uyuşmuyor: sonraki deneme baştan başlasın
                part.unlink(missing_ok=True)
            raise
        except OSError as e:
            tries -= 1
            if not tries or _disk_error(e):
                raise
            time.sleep(1)
    if sha256:
        h = hashlib.sha256()
        with open(part, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        if h.hexdigest() != sha256:
            part.unlink()
            raise ConnectionError("inen dosya bozuk")
    part.replace(dst)


def _fetch_hub(repo: str, revision: str, name: str, dst: Path, on_progress: Callable[[int], None] = lambda pct: None) -> None:
    from huggingface_hub import get_hf_file_metadata, hf_hub_url
    url = hf_hub_url(repo, name, revision=revision)
    etag = get_hf_file_metadata(url).etag or ""
    _fetch(url, dst, on_progress, etag if len(etag) == 64 else "")  # küçük dosyaların etiketi sha256 değil


def fetch_whisper(size: str, on_download: Callable[[int], None] = lambda pct: None) -> str:
    """Modelin yerel yolu. Önce önbelleğe bakar; internet yalnızca ilk indirmede gerekir."""
    from huggingface_hub import snapshot_download
    files = ["config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.*"]
    with _busy[size]:
        small = lambda **kw: Path(snapshot_download(REPOS[size], allow_patterns=files, **kw)) / "model.bin"
        try:
            if (model := small(local_files_only=True)).exists():
                return str(model.parent)
        except Exception:
            pass
        on_download(0)
        with _online():
            if not (model := small()).exists():
                _fetch_hub(REPOS[size], model.parent.name, model.name, model, on_download)
        return str(model.parent)


def fetch(size: str, device: str, on_download: Callable[[int], None] = lambda pct: None) -> None:
    """Modelin bu bilgisayarda gereken bütün dosyaları."""
    if size != "turbo" or device == "cuda":
        fetch_whisper(size, on_download)
    else:
        fetch_whisper(size, lambda pct: on_download(pct // 2))
        fetch_encoder(lambda pct: on_download(50 + pct // 2))


def fetch_encoder(on_download: Callable[[int], None] = lambda pct: None) -> Path:
    """Turbo'nun ekran kartında (DirectML: AMD/Intel/NVIDIA) çalışan kodlayıcısı.

    Yayımlanan model hep 30 sn işler; 10 sn'ye indirmek süreyi 570 ms'den ~200 ms'ye düşürdü.
    """
    with _busy["encoder"]:
        if not ENCODER.exists():
            on_download(0)
            ENCODER.parent.mkdir(parents=True, exist_ok=True)
            full = ENCODER.with_name("full.onnx")
            with _online():
                _fetch_hub("onnx-community/whisper-large-v3-turbo", "360ebcde2559d60bb474678be3c1de9ef347d01a", "onnx/encoder_model_fp16.onnx", full, on_download)
            try:
                shrink_encoder(str(full), ENCODER)
            finally:
                full.unlink(missing_ok=True)
    return ENCODER


def shrink_encoder(src: str, dst: Path) -> None:
    import onnx
    from onnx import numpy_helper as nh
    m, n = onnx.load(src), ENCODER_FRAMES // 2
    consts = list(m.graph.initializer) + [a.t for node in m.graph.node if node.op_type == "Constant" for a in node.attribute if a.name == "value"]
    for t in consts:
        if t.name == "embed_positions.weight":
            t.CopyFrom(nh.from_array(np.ascontiguousarray(nh.to_array(t)[:n]), t.name))
        elif t.data_type == onnx.TensorProto.INT64 and (v := nh.to_array(t)).size and (v == 1500).any():
            t.CopyFrom(nh.from_array(np.where(v == 1500, n, v).astype(np.int64), t.name))
    dims = m.graph.input[0].type.tensor_type.shape.dim
    dims[0].ClearField("dim_param")
    dims[0].dim_value, dims[2].dim_value = 1, ENCODER_FRAMES
    del m.graph.value_info[:]
    m.graph.output[0].type.tensor_type.ClearField("shape")
    part = dst.with_suffix(".part")
    onnx.save(m, str(part))
    part.replace(dst)


def downloaded(size: str, device: str = "cpu") -> bool:
    """Model hazır mı? (faster_whisper'ı yüklemeden hızlı bakış)"""
    from huggingface_hub.constants import HF_HUB_CACHE
    return any(Path(HF_HUB_CACHE).glob(f"models--{REPOS[size].replace('/', '--')}/snapshots/*/model.bin")) and (
        size != "turbo" or device == "cuda" or ENCODER.exists())


class _GpuEncoder:
    """Kodlayıcı ekran kartında; çözücü CTranslate2 ile işlemcide kalır."""

    def __init__(self, path: Path):
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("DirectML yok")
        o = ort.SessionOptions()
        o.enable_mem_pattern, o.log_severity_level = False, 3
        o.add_session_config_entry("ep.dml.disable_graph_fusion", "1")  # aynı hız, ekran kartı belleği 2,5 yerine 1,3 GB
        self._s = ort.InferenceSession(str(path), o, providers=[("DmlExecutionProvider", {"performance_preference": "high_performance"}),
                                                                "CPUExecutionProvider"])
        self._in = self._s.get_inputs()[0]
        for _ in range(4):
            t0 = time.perf_counter()
            self(np.zeros((1, self._in.shape[1], 100), np.float32))
        if time.perf_counter() - t0 > 0.8:
            raise RuntimeError("ekran kartı yavaş")

    def __call__(self, features: np.ndarray) -> np.ndarray:
        x = np.zeros((1, features.shape[1], ENCODER_FRAMES), np.float16 if "16" in self._in.type else np.float32)
        x[..., :features.shape[-1]] = features[..., :ENCODER_FRAMES]
        return self._s.run(None, {self._in.name: x})[0].astype(np.float32)


def _short_context_model(*args, gpu: Optional[_GpuEncoder] = None, **kw):
    """Whisper 2 sn'lik cümleyi de 30 sn'ye tamamlayıp işler; boş kısmı kodlamamak ~3 kat hızlandırır.

    Küçük modeller 10 sn'nin altında tekrara düşüyor (ölçüldü). Turbo'da kodlayıcı hep 10 sn işler, çıktısının boş ucu kesilir.
    """
    import ctranslate2
    from faster_whisper import WhisperModel

    class Model(WhisperModel):
        min_frames = MIN_FRAMES
        _last = (None, None)
        _whole = False

        def detect_language(self, *a, **k):
            self._whole = True  # kısaltılmış çıktıyla turbo her dile "İngilizce" diyor
            try:
                return super().detect_language(*a, **k)
            finally:
                self._whole = False

        def encode(self, features):
            features = features if features.ndim == 3 else features[None]
            used = np.flatnonzero(np.any(features != 0, axis=tuple(range(features.ndim - 1))))
            used = int(used[-1]) + 101 if len(used) else 0
            n = min(features.shape[-1], max(self.min_frames, used))
            x = np.ascontiguousarray(features[..., :n + n % 2])
            # Dil algılama ile yazıya dökme aynı sesi (son kare dışında) ayrı ayrı kodlatıyor; ikincisi buradan döner.
            old, out = self._last
            m = max(0, used - 104)
            if old is None or abs(old.shape[-1] - x.shape[-1]) > 2 or not np.array_equal(old[..., :m], x[..., :m]) or not m:
                out = self.gpu(x) if self.gpu else super().encode(x)
                self._last = (x, out)
            if self.gpu:
                cut = None if self._whole else max(200, used // 2 + 150)  # daha sıkı kesince tekrara düşüyor
                return ctranslate2.StorageView.from_array(np.ascontiguousarray(out[:, :cut]))
            return out
    model = Model(*args, **kw)
    model.gpu = gpu  # sınıfın kapanışında dursaydı model bırakılınca ekran kartı belleği boşalmazdı (ölçüldü: her seferinde 2,5 GB)
    return model


class WhisperASR:
    """turbo ekran kartında çalışırken yanında hızlı bir model de durur: önizlemeyi hızlısı, biten cümleyi turbo yazar."""

    def __init__(self, hw: HardwareProfile, size: str = "auto", device: str = "auto",
                 on_state: Callable[..., None] = lambda kind, detail="": None):
        self._last_lang: Optional[str] = None
        self._fast, self._on_state = None, on_state
        download = lambda pct: on_state("downloading", str(pct))
        if hw.device == "cuda" and device != "cpu":
            try:
                self._load(hw.recommended_model if size == "auto" else size, "cuda", hw, download)
                self.transcribe(np.zeros(16000, np.float32), "en", vad=False)  # eksik CUDA DLL'i ancak burada belli olur
                return
            except Exception as e:
                print(f"[asr] CUDA kullanılamadı, CPU'ya geçiliyor: {e}")
        small = self._small = cpu_model(hw.cpu_cores, hw.total_ram_mb)
        self._load(small if size in ("auto", "turbo") else size, "cpu", hw, download)
        if size == "turbo":
            self._fast, self.size = self._model, size
            threading.Thread(target=self._load_turbo, args=(hw, on_state), daemon=True, name="turbo").start()

    def _load(self, size: str, device: str, hw: HardwareProfile, on_download, gpu=None) -> None:
        self.size, self.device = size, device
        self._model = _short_context_model(fetch_whisper(size, on_download), device=device, gpu=gpu,
                                           cpu_threads=hw.threads, compute_type=hw.compute_type if device == "cuda" else "int8")

    def _load_turbo(self, hw: HardwareProfile, on_state) -> None:
        """Açılış ~10 sn sürer; o arada hızlı model çalışır, kullanıcı beklemez."""
        try:
            waited = []
            download = lambda pct: (waited.append(pct), on_state("downloading", str(pct)))
            fetch("turbo", "cpu", download)
            self._load("turbo", "cpu", hw, download, _GpuEncoder(ENCODER))
            if waited:
                on_state("ready", "turbo")
        except Exception as e:
            self._drop_turbo(e)

    def _drop_turbo(self, e: Exception) -> None:
        print(f"[asr] turbo kullanılamadı: {type(e).__name__}: {e}")
        self._model, self._fast, self.size = self._fast or self._model, None, self._small
        self._on_state("offline" if isinstance(e, ConnectionError) else "slower", self.size)

    @property
    def tiered(self) -> bool:
        """İki model birlikte hazır mı (turbo açılırken değil)."""
        return self._fast is not None and self._model is not self._fast

    def transcribe(self, pcm: np.ndarray, lang: Optional[str] = None, sensitivity: float = 0.0,
                   vad: bool = True, live: bool = False, before: tuple[str, str] = ("", "")) -> tuple[str, str]:
        """(metin, dil). Dil tahmini `sensitivity`'den zayıfsa son emin olunan dil kullanılır.

        3 sn'den kısa seste tahmin sık yanıldığı için en az %80 eminlik aranır.
        `before`: önceki cümle (metin, dil). Turbo onsuz ara sıra küçük harfli ve noktasız yazıyor, çeviri de bozuluyordu.
        """
        fast = self._fast
        model = fast if live and fast else self._model
        try:
            return self._run(model, model is not fast and self.size == "turbo", pcm, lang, sensitivity, vad, live, before)
        except Exception as e:  # ekran kartı sürücüsü sıfırlandı veya belleği doldu: çeviri hızlı modelle sürsün
            if fast is None or model is fast:
                raise
            self._drop_turbo(e)
            return self._run(fast, False, pcm, lang, sensitivity, vad, live, before)

    def _run(self, model, exact: bool, pcm: np.ndarray, lang: Optional[str], sensitivity: float, vad: bool, live: bool,
             before: tuple[str, str]) -> tuple[str, str]:
        guessed = live and lang is None and self._last_lang
        if guessed:
            lang = guessed  # dil değişimine cümle bitince karar verilir

        def run(language, prompt=None):
            # Tek geçiş (temperature=0) + beam 1: gecikme sabit ve düşük kalır.
            guard = 0 if exact or (language or self._last_lang) in _MULTIBYTE else 3
            return model.transcribe(pcm, language=language, beam_size=1, temperature=0.0, vad_filter=vad, no_repeat_ngram_size=guard,
                                    condition_on_previous_text=False, initial_prompt=prompt, without_timestamps=True,
                                    max_new_tokens=len(pcm) * 15 // 16000 + 20)  # döngüye girerse saniyelerce sürmesin
        context = lambda language: before[0][-200:] or None if exact and before[1] == language else None  # başka dildeki bağlam yanıltır
        segs, info = run(lang, context(lang))
        if vad and info.duration_after_vad < 0.2:
            return "", info.language
        if lang is None:
            if info.language_probability >= (max(sensitivity, .8) if len(pcm) < 48000 else sensitivity):
                self._last_lang = info.language
            elif self._last_lang and self._last_lang != info.language:
                segs, info = run(self._last_lang)
            elif live and not self._last_lang:
                return "", info.language  # dil henüz belli değil: yanlış dilde önizleme gösterme
            info.transcription_options.initial_prompt = context(info.language)  # segs tembel: çözme daha başlamadı
        segs = list(segs)
        if any(s.compression_ratio >= 2.4 for s in segs) and not exact:  # tekrara düştü: tam pencereyle bir kez daha dene
            model.min_frames = 3000
            try:
                segs = list(run(info.language)[0])
            finally:
                model.min_frames = MIN_FRAMES
        # Whisper'ın uydurduğu metinleri ele: sessizlik/müzik, tekrar, aynı anda eşit yükseklikte konuşanlar.
        floor = -0.7 if exact or live else -1.0
        text = " ".join(s.text.strip() for s in segs if s.compression_ratio < 2.4 and s.avg_logprob > floor
                        and not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8))
        if guessed and not text:  # anlaşılmadı: konuşma başka dile geçmiş olabilir
            segs, info = run(None)
            if info.language != guessed and info.language_probability >= .8:
                text = " ".join(s.text.strip() for s in segs if s.compression_ratio < 2.4 and s.avg_logprob > floor)
        return text.strip() if re.search(r"\w", text) else "", info.language  # yalnızca "..." veya "♪": altyazı değil


# ---------------------------------------------------------------- Yerel çeviri
class LocalTranslator:
    """OPUS ve Argos dil paketlerini doğrudan CTranslate2 ile çalıştırır (argostranslate/PyTorch gerekmez)."""

    def __init__(self, root: Path = PACKS_DIR):
        self.root = root
        self._loaded: dict = {}
        self._lock = threading.Lock()

    def _has(self, src: str, dst: str) -> bool:
        return (self.root / f"{src}_{dst}" / "metadata.json").exists()

    def route(self, src: str, dst: str) -> Optional[list[tuple[str, str]]]:
        """Kurulu paketlerle izlenecek yol: doğrudan veya İngilizce üzerinden."""
        if self._has(src, dst):
            return [(src, dst)]
        if self._has(src, "en") and self._has("en", dst):
            return [(src, "en"), ("en", dst)]
        return None

    def installed(self) -> list[tuple[str, str]]:
        return sorted(tuple(p.parent.name.split("_", 1)) for p in self.root.glob("*_*/metadata.json") if not p.parent.suffix)

    def remove(self, src: str, dst: str) -> None:
        with self._lock:
            self._loaded.pop((src, dst), None)
            trash = self.root / f"{src}_{dst}.tmp"
            shutil.rmtree(trash, ignore_errors=True)
            (self.root / f"{src}_{dst}").rename(trash)  # önce adı değişir: yarım silinmiş paket kurulu görünmez
        shutil.rmtree(trash, ignore_errors=True)

    def unload(self) -> None:
        with self._lock:
            self._loaded.clear()

    def _get(self, pair: tuple[str, str]):
        with self._lock:
            if pair not in self._loaded:
                import ctranslate2
                import sentencepiece
                d = self.root / "_".join(pair)
                sp = lambda name: sentencepiece.SentencePieceProcessor(model_proto=(d / name).read_bytes())
                opus = (d / "source.spm").exists()
                self._loaded[pair] = (
                    ctranslate2.Translator(str(d), compute_type="int8", intra_threads=3),
                    sp("source.spm" if opus else "sentencepiece.model"), sp("target.spm") if opus else None,
                    json.loads((d / "metadata.json").read_text(encoding="utf-8")).get("target_prefix", ""))
            return self._loaded[pair]

    def translate(self, text: str, src: str, dst: str, live: bool = False) -> Optional[str]:
        for pair in self.route(src, dst) or ():
            model, sp, target, prefix = self._get(pair)
            sentences = [s for s in re.split(r"(?<=[.!?。！？])(?<!\b[MD]r\.)(?<!\bM[rs]s\.)(?<!\bMs\.)(?<!\bSt\.)(?<!\d\.)(?:\s+|(?<=[。！？]))", text) if s.strip()]
            tokens = [sp.encode(s, out_type=str) + (["</s>"] if target else []) for s in sentences]
            # Yarım cümlede model aynı sözcüğü sonsuza dek yineleyebiliyor: yineleme ve uzunluk sınırlı.
            res = model.translate_batch(tokens, beam_size=1 if live else 4, no_repeat_ngram_size=3, repetition_penalty=1.0 if target else 1.1,
                                        max_decoding_length=2 * max(map(len, tokens), default=0) + 12,
                                        target_prefix=[[prefix]] * len(sentences) if prefix else None,
                                        replace_unknowns=True)
            hyps = [r.hypotheses[0][1 if prefix else 0:] for r in res]
            text = " ".join((target.decode(h) if target else "".join(h).replace("▁", " ")).strip() for h in hyps)
        return text if self.route(src, dst) else None

    def install(self, src: str, dst: str, on_progress: Callable[[int], None]) -> None:
        """src→dst için gereken paketleri indirir. Desteklenmiyorsa LookupError, bağlantı yoksa ConnectionError."""
        with _busy["packs"], _online():
            self._install(src, dst, on_progress)

    def _install(self, src: str, dst: str, on_progress) -> None:
        if (src, dst) in OPUS:
            if not (self.root / f"{src}_{dst}" / "source.spm").exists():
                self._download_opus((src, dst), on_progress)
            return
        with _open(ARGOS_INDEX, 20) as r:
            index = json.loads(r.read())
        ours = lambda code: "no" if code == "nb" else code  # Argos Norveççeyi "nb" diye adlandırır
        avail = {(ours(p["from_code"]), ours(p["to_code"])): p for p in sorted(
            index, key=lambda p: [int(n) for n in re.findall(r"\d+", p["package_version"])])}
        need = [(src, dst)] if (src, dst) in avail else [(src, "en"), ("en", dst)]
        if any(p not in avail for p in need):
            raise LookupError(f"{src} → {dst}")
        for pair in need:
            if pair in OPUS:
                self._install(*pair, on_progress)
            elif not self._has(*pair):
                self._download(next(u for u in avail[pair]["links"] if u.startswith("https://")), pair, on_progress)

    def _download_opus(self, pair: tuple[str, str], on_progress) -> None:
        tmp = self.root / f"{'_'.join(pair)}.new"
        tmp.mkdir(parents=True, exist_ok=True)  # önceki deneme yarım kaldıysa oradan sürer
        for f in ("config.json", "shared_vocabulary.json", "source.spm", "target.spm", "model.bin"):
            if not (tmp / f).exists():
                _fetch_hub(f"ooeoeo/opus-mt-tc-big-{pair[0]}-{pair[1]}-ct2-float16", OPUS[pair], f, tmp / f, on_progress if f == "model.bin" else lambda pct: None)
        (tmp / "metadata.json").write_text("{}")
        self._swap(tmp, pair)

    def _swap(self, tmp: Path, pair: tuple[str, str]) -> None:
        with self._lock:
            self._loaded.pop(pair, None)
            shutil.rmtree(self.root / "_".join(pair), ignore_errors=True)
            tmp.rename(self.root / "_".join(pair))

    def _download(self, url: str, pair: tuple[str, str], on_progress) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        name = "_".join(pair)
        archive, tmp = self.root / url.rsplit("/", 1)[-1], self.root / f"{name}.tmp"  # dosya adı sürümü içerir
        _fetch(url, archive, on_progress)
        try:
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir()
            with zipfile.ZipFile(archive) as z:
                for info in z.infolist():
                    parts = info.filename.split("/")
                    # Yalnızca gereken dosyalar, yalnızca dosya adıyla: arşiv klasör dışına yazamaz.
                    if parts[-1] and (parts[-2:-1] == ["model"] or parts[-1] in ("sentencepiece.model", "metadata.json")):
                        with z.open(info) as s, open(tmp / Path(parts[-1]).name, "wb") as f:
                            shutil.copyfileobj(s, f)
            if not (tmp / "sentencepiece.model").exists() or not (tmp / "model.bin").exists():
                raise LookupError(f"{pair[0]} → {pair[1]}")
            self._swap(tmp, pair)
        finally:
            archive.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- Web çevirisi
@lru_cache(maxsize=1)
def _client():
    """Bağlantıyı açık tutar: her cümlede yeniden TLS kurmak gecikmeyi belirgin artırıyordu. Thread güvenlidir."""
    import httpx
    return httpx.Client(headers=_HEADERS, timeout=4, verify=ssl.create_default_context(),  # Windows sertifika deposu
                        limits=httpx.Limits(keepalive_expiry=60))


def _get_json(url: str, params: dict):
    import httpx
    try:
        r = _client().get(url, params=params)
    except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
        r = _client().get(url, params=params)  # sunucu boşta kalan bağlantıyı kapatmış: yenisiyle dene
    r.raise_for_status()
    return r.json()


def _google(text: str, src: str, dst: str) -> str:
    code = {"zh": "zh-CN"}
    data = _get_json("https://translate.googleapis.com/translate_a/single",
                     {"client": "gtx", "sl": code.get(src, src), "tl": code.get(dst, dst), "dt": "t", "q": text})
    return "".join(p[0] for p in data[0] if p and p[0])


def _mymemory(text: str, src: str, dst: str) -> str:
    data = _get_json("https://api.mymemory.translated.net/get", {"q": text, "langpair": f"{src}|{dst}"})
    # Kota/hata mesajları da translatedText içinde gelir; altyazıya basılmasın.
    if str(data.get("responseStatus")) != "200" or data.get("quotaFinished"):
        raise OSError("mymemory")
    return data["responseData"]["translatedText"]


class WebTranslator:
    def __init__(self):
        self._providers = [("Google", _google), ("MyMemory", _mymemory)]
        self._retry_at: dict[str, float] = {}

    def translate(self, text: str, src: str, dst: str) -> Optional[tuple[str, str]]:
        for name, fn in self._providers:
            if time.monotonic() < self._retry_at.get(name, 0):
                continue
            try:
                if out := fn(text, src, dst).strip():
                    return out, name
            except Exception as e:
                print(f"[translate] {name}: {type(e).__name__}")  # ayrıntı yazılmaz: adres konuşma metnini içerir
                self._retry_at[name] = time.monotonic() + 30  # internet yokken her cümlede bekleme
        return None


class TranslationRouter:
    """auto: yerel paket varsa yerel, yoksa web. online: önce web. offline: asla ağa çıkmaz.

    online modda paket de kuruluysa süren cümle yerelde anında, biten cümle webde çevrilir.
    """

    def __init__(self, mode: str = "auto"):
        self.mode = mode
        self.local = LocalTranslator()
        self.web = WebTranslator()
        self._cache: OrderedDict = OrderedDict()  # canlı önizlemede çevrilen cümle bitince yeniden sorulmasın

    def _local(self, text, src, dst, live=False):
        try:
            out = self.local.translate(text, src, dst, live)
        except Exception as e:
            print(f"[translate] yerel hata {src}->{dst}: {e}")
            return None
        return (out, "OPUS" if (src, dst) in OPUS else "Argos") if out else None

    def is_local(self, src: str, dst: str, live: bool = False) -> bool:
        return src == dst or self.mode == "offline" or (
            self.local.route(src, dst) is not None and (self.mode == "auto" or live))

    def warm_up(self, src: str, dst: str) -> None:
        """İlk altyazı model yükleme veya bağlantı kurma beklemesin."""
        src = "en" if src == "auto" else src
        try:
            for pair in self.local.route(src, dst) or ():
                self.local._get(pair)
            if not self.is_local(src, dst):
                _client().get("https://translate.googleapis.com/")
        except Exception as e:
            print(f"[translate] ısınma: {type(e).__name__}")

    def translate(self, text: str, src: str, dst: str, live: bool = False) -> Optional[tuple[str, str]]:
        """(çeviri, motor) veya çevrilemediyse None."""
        if src == dst:
            return text, ""
        mode = "auto" if live and self.mode == "online" else self.mode
        local = lambda *a: self._local(*a, live)
        key = (mode, text, src, dst, live and self.is_local(src, dst, live))  # yerelde önizleme hızlı, son hâl titiz çevrilir
        if hit := self._cache.get(key):
            return hit
        steps = {"offline": [local], "online": [self.web.translate, local]}.get(
            mode, [local, self.web.translate])
        for step in steps:
            if out := step(text, src, dst):
                self._cache[key] = out
                while len(self._cache) > 32:
                    self._cache.popitem(last=False)
                return out
        return None
