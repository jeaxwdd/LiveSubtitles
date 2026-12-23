"""Çalıştır: python tests/test_core.py  (ağ, ses aygıtı ve model gerektirmez)"""
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["JEAXLIVE_DIR"] = tempfile.mkdtemp()

import numpy as np

from jeaxlive import config, engines, hotkeys, i18n
from jeaxlive.audio_capture import BLOCK, Chunk, Segmenter
from jeaxlive.hardware import cpu_model, detect
from jeaxlive.pipeline import Pipeline, _live


def feed(seg, levels):
    out = []
    for i, lvl in enumerate(levels):
        r = seg.feed(np.full(BLOCK, i, np.float32), lvl, lvl > 0)
        if r is not None and r.kind == "final":
            out.append(sorted(set(r.pcm.astype(int).tolist())))
    return out


def test_segmenter():
    new = lambda: Segmenter(500, 3000, 7000)
    assert feed(new(), [0] * 5 + [1] * 10 + [0] * 5) == [list(range(2, 20))]       # ön ek + sessizlikte kesme
    assert feed(new(), [1] + [0] * 20) == []                                       # tek tık sesi atılır
    assert feed(new(), [1] * 32 + [0] * 2)[0] == list(range(34))                   # uzun cümlede 200 ms yeter
    levels = [1.0] * 200
    levels[65] = 0.5
    segs = feed(new(), levels)
    assert segs[0] == list(range(66))                                              # en sessiz yerden kesilir
    flat = [i for s in segs for i in s]
    assert flat == list(range(len(flat)))                                          # tekrar/kayıp yok


def test_live_chunks():
    seg, got = Segmenter(500, 3000, 7000), []
    for lvl in [1] * 12 + [0] * 5:
        if c := seg.feed(np.ones(BLOCK, np.float32), lvl, lvl > 0):
            got.append((c.kind, len(c.pcm) // BLOCK, c.key))
    assert got == [("live", n, (0, n - 1)) for n in range(5, 13)] + [("pause", 13, (0, 11)), ("final", 17, (0, 11))]


def test_split_sentence_is_translated_whole():
    seg, got = Segmenter(500, 3000, 7000), []
    for lvl in [1] * 75:
        c = seg.feed(np.ones(BLOCK, np.float32), lvl, True)
        if c and c.kind == "final":
            got.append(c.unfinished)
    assert got == [True]
    p, caps, _states, _asr = make_pipeline(iter(["when I was", "young we left.", "Next one."]))
    asked = []
    p.router.translate = lambda t, s, d, live=False: (d == "tr" and asked.append(t), (t, "x"))[1]
    p.start()
    first = chunk("final", 0)
    first.unfinished = True
    second = chunk("final", 1)
    second.line = 0
    for i, c in enumerate((first, second, chunk("final", 2))):
        p.push(c)
        wait(lambda: len(caps) == i + 1)
    assert asked == ["when I was", "when I was young we left.", "Next one."]
    assert [c.line for c in caps] == [0, 0, 2]
    assert _asr.asked == [("", ""), ("when I was", "en"), ("young we left.", "en")]   # tanımaya önceki cümle bağlam olur
    p.stop()

    p, caps, _states, _asr = make_pipeline(iter(["It is over.", "taslak yazı", "A new start."]))
    p.router.translate = lambda t, s, d, live=False: (t, "x")
    p.start()
    p.push(first)
    wait(lambda: len(caps) == 1)
    p.push(chunk("live", 1))
    wait(lambda: len(caps) == 2)
    second.key = (1, 5)
    p.push(second)
    wait(lambda: len(caps) == 3)
    assert [(c.line, c.primary) for c in caps] == [(0, "It is over."), (1, "taslak yazı…"), (1, "A new start.")]  # bitmiş cümle eklenmez
    p.stop()


def test_draft_then_exact():
    """İki model: taslak hemen çıkar, doğru model aynı cümleyi sonra düzeltir; geç kalan taslak onu ezmez."""
    p, caps, _states, asr = make_pipeline(iter(()))
    asr.tiered = True
    gate = threading.Event()
    asr.transcribe = lambda self, pcm, lang, sens, live, before: ("taslak metin" if live else gate.wait(5) and "doğru metin", "en")
    p.router.translate = lambda t, s, d, live=False: (t, "x")
    p.start()
    p.push(chunk("pause", 0, 5))
    wait(lambda: len(caps) == 1)
    assert caps[0].partial and caps[0].primary == "taslak metin"
    gate.set()
    wait(lambda: len(caps) == 2)
    p.push(chunk("final", 0, 5))
    p.push(chunk("live", 0, 5))
    time.sleep(0.2)
    assert [c.primary for c in caps] == ["taslak metin", "doğru metin"] and not caps[1].partial
    p.stop()


def test_config():
    c = config.Config.load()
    c.save_user(**{"a.b.c": 1, "overlay.cx": None})
    c.save_user(**{"a.b.d": 2})
    assert config.Config.load().get("a.b") == {"c": 1, "d": 2}
    bad = {"overlay": {"font_size": "x", "width": 900, "opacity": 1, "cx": None, "eski": [1]}, "languages": None, "hotkeys": {"toggle_dual": ""}, "mode": 3}
    c = config.Config(config.Config.load()._d, bad)                                 # bozuk değer varsayılana döner, sağlamlar kalır
    assert [c.get(k) for k in ("overlay.font_size", "overlay.width", "overlay.opacity", "overlay.eski", "languages.source", "hotkeys.toggle_dual", "mode")
            ] == [18, 900, 1, [1], "auto", "", "auto"]
    config.USER_PATH.write_text("{bozuk", encoding="utf-8")
    assert config.Config.load().get("mode") == "auto"
    assert config.USER_PATH.with_suffix(".bad").exists()


def test_hotkeys():
    assert hotkeys.parse("ctrl+alt+shift+s") == (7, ord("S"))
    assert hotkeys.parse("Ctrl + F5") == (2, 0x74)
    for bad in ("ctrl+alt", "ctrl+ş", ""):
        try:
            hotkeys.parse(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    failed = []
    h = hotkeys.HotkeyService({None: lambda: None, "ctrl+ş": lambda: None}, failed.append)  # null: kapalı, diğerleri sürer
    h.start()
    assert h._ready.wait(2)
    h.stop()
    assert failed == [["ctrl+ş"]] and not h._thread.is_alive()


def test_router():
    r = engines.TranslationRouter("offline")
    calls = []
    r.web.translate = lambda *a: calls.append(a) or ("web", "Google")
    assert r.translate("hi", "en", "tr") is None and not calls                     # offline asla ağa çıkmaz
    assert r.translate("hi", "en", "en") == ("hi", "")
    r.mode = "auto"
    r._cache.clear()
    assert r.translate("hi", "en", "tr") == ("web", "Google")
    r.local.translate = lambda *a: "yerel"
    assert r.translate("hi", "en", "tr") == ("web", "Google")                      # önbellek
    r._cache.clear()
    assert r.translate("hi", "en", "tr") == ("yerel", "OPUS")
    r.mode = "online"
    assert r.translate("hi", "en", "tr") == ("web", "Google")


def test_web_backoff():
    w, n = engines.WebTranslator(), []
    def fail(*a):
        n.append(1)
        raise OSError
    w._providers = [("x", fail)]
    assert w.translate("a", "en", "tr") is None and w.translate("a", "en", "tr") is None
    assert len(n) == 1


def wait(cond):
    end = time.time() + 5
    while not cond():
        assert time.time() < end
        time.sleep(0.005)


def make_pipeline(texts, delay=0.0):
    asked = []
    class ASR:
        calls = 0
        def __init__(self, hw, size, device, on_download):
            self.size = "base" if size == "auto" else size
        def transcribe(self, pcm, lang, sens, live, before):
            asked.append(before)
            ASR.calls += 1
            time.sleep(delay)
            return next(texts), "en"
    caps, states, ASR.asked = [], [], asked
    cfg = config.Config.load()
    cfg.update({"languages.primary": "tr", "languages.secondary": "en"})
    p = Pipeline(cfg, detect(), caps.append, lambda s, d: states.append((s, d)), asr_factory=ASR)
    p.router.warm_up = lambda *a: None
    p.router.translate = lambda t, s, d, live=False: (d, "x")
    return p, caps, states, ASR


def chunk(kind, no, last=0, ms=1000):
    return Chunk(np.zeros(16 * ms, np.float32), kind, (no, last), time.monotonic(), no)


def test_pipeline_restart_and_downgrade():
    assert _live("Hiç kimse hiç kimse yok.") == "Hiç kimse yok…" and _live("I should have have have") == "I should have…"
    p, caps, states, _asr = make_pipeline((f"cümle {i}" for i in range(99)), 0.02)
    p.start()
    for i in range(3):                                                             # 10 ms ses, 20 ms işlem: yavaş
        p.push(chunk("final", i, ms=10))
        wait(lambda: len(caps) == i + 1)
    assert (caps[0].primary, caps[0].secondary) == ("tr", "en")
    wait(lambda: ("ready", "tiny") in states)
    p.stop()
    p.start()
    p.push(chunk("live", 0))
    wait(lambda: len(caps) == 4)
    assert caps[3].partial and caps[3].primary == "tr…" and not caps[2].partial
    p.stop()
    p.push(chunk("final", 1))
    time.sleep(0.2)
    assert len(caps) == 4                                                          # durunca altyazı gelmez


def test_failed_downgrade_keeps_working_model():
    """Yavaş bilgisayar + internet yok: küçük model indirilemezse eldeki modelle sürer."""
    p, caps, _states, _asr = make_pipeline((f"cümle {i}" for i in range(99)), 0.02)
    make, tried = p._asr_factory, []
    def factory(hw, size, *a):
        tried.append(size)
        if size == "tiny":
            raise OSError("internet yok")
        return make(hw, size, *a)
    p._asr_factory = factory
    p.start()
    for i in range(8):
        p.push(chunk("final", i, ms=10))
        wait(lambda: len(caps) == i + 1)
    assert tried == ["auto", "tiny", "auto"]
    p.stop()


def test_download_resumes():
    """Bağlantı kesilince de uygulama kapanınca da inen kısım kaybolmaz; bozuk dosya kabul edilmez."""
    import hashlib
    from http.server import BaseHTTPRequestHandler, HTTPServer
    body, asked, cuts = os.urandom(900_000), [], [300_000]
    class Hub(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def do_GET(self):
            start = int(self.headers["Range"][6:-1])
            asked.append(start)
            self.send_response(206)
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            self.wfile.write(body[start:start + cuts.pop()] if cuts else body[start:])
    server = HTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    d, seen = Path(tempfile.mkdtemp()), []
    part = d / "model.bin.part"
    get = lambda: engines._fetch(f"http://127.0.0.1:{server.server_port}/", d / "model.bin", seen.append, hashlib.sha256(body).hexdigest())
    get()
    assert (d / "model.bin").read_bytes() == body and asked == [0, 299_999] and seen[-1] == 100 and not part.exists()
    for half in (body[:500_000], body):                                            # önceki açılıştan kalan; tamamı inmişken kapatılan
        part.write_bytes(half)
        get()
        assert (d / "model.bin").read_bytes() == body and asked[-1] == len(half) - 1
    part.write_bytes(b"x" * 500_000)                                               # elektrik kesilince bozulan
    try:
        get()
        raise AssertionError
    except ConnectionError:
        assert not part.exists()
    server.shutdown()


def test_no_internet_is_said_plainly():
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError
    real, half = huggingface_hub.snapshot_download, tempfile.mkdtemp()              # half: model.bin'i inmemiş klasör
    def fetch(answer):
        def download(repo, **kw):
            if isinstance(answer, Exception):
                raise answer
            return answer
        def no_file(*a):
            raise LocalEntryNotFoundError("sunucu yok")
        huggingface_hub.snapshot_download, engines._fetch_hub, hub = download, no_file, engines._fetch_hub
        try:
            engines.fetch_whisper("base")
        except Exception as e:
            return type(e)
        finally:
            huggingface_hub.snapshot_download, engines._fetch_hub = real, hub
    assert fetch(LocalEntryNotFoundError("sunucu yok")) is ConnectionError and fetch(half) is ConnectionError
    assert fetch(OSError(28, "disk dolu")) is OSError
    p, _caps, states, _asr = make_pipeline(iter(()))
    def factory(*a):
        raise ConnectionError("Got: ConnectError")
    p._asr_factory = factory
    p.start()
    wait(lambda: ("offline", "") in states)
    p.stop()


def test_language_search():
    from jeaxlive.widgets import _plain
    assert _plain(" ingilizce ") in _plain("İngilizce") and _plain("ISPANYOLCA") == _plain("İspanyolca") and _plain("français") == _plain("Francais")
    assert _plain("日本") in _plain("日本語") and _plain("한국") in _plain("한국어")


def test_language_variants_use_listed_code():
    p, _caps, _states, asr = make_pipeline(iter(()))
    for heard, code in (("nn", "no"), ("yue", "zh"), ("en", "en")):
        asr.transcribe = lambda self, *a, **k: ("x", heard)
        assert p._transcribe(asr(None, "auto", "", None), chunk("final", 0), False) == ("x", code)


def test_pipeline_pause_result_is_reused():
    p, caps, _states, asr = make_pipeline(iter("abc"))
    p.start()
    p.push(chunk("pause", 0, 5))
    wait(lambda: len(caps) == 1)
    p.push(chunk("final", 0, 5))
    time.sleep(0.2)
    assert asr.calls == 1 and len(caps) == 1 and not caps[0].partial
    p.stop()


def test_pipeline_late_translation_never_overwrites():
    p, caps, _states, _asr = make_pipeline(iter(["yavaş", "hızlı"]))
    release = threading.Event()
    p.router.translate = lambda t, s, d, live=False: (t == "yavaş" and release.wait(5), (t, "x"))[1]
    p.start()
    p.push(chunk("final", 0))
    time.sleep(0.1)
    p.push(chunk("final", 1))
    wait(lambda: len(caps) == 1)                                                   # yavaş çeviri yenisini bekletmez
    release.set()
    time.sleep(0.1)
    assert [(c.line, c.primary) for c in caps] == [(1, "hızlı"), (0, "yavaş")]      # kaybolmaz; pencere üst satıra koyar
    p.stop()


def test_late_sentence_goes_above():
    from types import SimpleNamespace as NS
    from jeaxlive.app import JeaxLiveApp
    from jeaxlive.pipeline import CaptionEvent
    shown, quiet = [], lambda *a, **k: None
    app = NS(_line=-1, _prev=-1, _final=("", 0), _above="", _current=("", ""), overlay=NS(show_caption=lambda a, b: shown.append(a)),
             ui=NS(set_latency=quiet, set_status=quiet), _show_listening=quiet)
    say = lambda line, text: JeaxLiveApp._on_caption(app, CaptionEvent(text, "", "x", 1, True, line=line))
    say(1, "B")
    say(0, "A")                                                                    # hiç gösterilmemişti
    say(0, "A.")                                                                   # düzeltme
    say(2, "C")
    say(0, "A!")                                                                   # iki cümle geride: artık gereksiz
    assert shown == ["B", "A\nB", "A.\nB", "B\nC"]


def test_repeated_sentence_is_shown_again():
    p, caps, _states, _asr = make_pipeline(iter(["Thank you.", "Thank you."]))
    p.start()
    for i in range(2):
        p.push(chunk("final", i))
        wait(lambda: len(caps) == i + 1)
    p.stop()


def test_preview_text_is_not_final():
    """Önizleme dili tahmin eder, ilk cümlede boş da dönebilir: duraklamada ses aynı olsa da yeniden tanınır."""
    p, caps, _states, _asr = make_pipeline(iter(["", "Merhaba millet."]))
    p.start()
    p.push(chunk("live", 0, 5))
    wait(lambda: _asr.calls == 1)
    p.push(chunk("pause", 0, 5))
    wait(lambda: len(caps) == 1)
    p.stop()


def test_restart_retries_failed_turbo():
    p, _caps, states, _asr = make_pipeline(iter(()))
    p.cfg.update({"offline.model_size": "turbo"})
    p.start()
    wait(lambda: ("ready", "turbo") in states)
    p._warm[1].size = "base"                                                       # ekran kartı hatasından sonraki hâl
    p.stop()
    states.clear()
    p.start()
    wait(lambda: states[-1:] == [("ready", "turbo")])
    p.stop()


def test_gpu_failure_falls_back():
    """Ekran kartı çalışırken hata verirse o cümle de sonrakiler de hızlı modelle yazılır."""
    a, said = object.__new__(engines.WhisperASR), []
    a._fast, a._model, a._small, a.size, a._on_state = "fast", "turbo", "base", "turbo", lambda *s: said.append(s)
    def run(model, exact, *rest):
        if model == "turbo":
            raise Exception("DXGI_ERROR_DEVICE_REMOVED")
        return model, exact
    a._run = run
    assert a.transcribe(None) == ("fast", False) and a.transcribe(None) == ("fast", False)
    assert said == [("slower", "base")] and not a.tiered and a.size == "base"


def test_quick_restart_loads_once():
    p, _caps, states, _asr = make_pipeline(iter(()))
    made, make = [], p._asr_factory
    p._asr_factory = lambda *a: (made.append(1), time.sleep(.2), make(*a))[2]
    for _ in range(4):
        p.start()
        time.sleep(.03)
        p.stop()
    p.start()
    wait(lambda: ("ready", "base") in states)
    time.sleep(.3)
    assert len(made) == 1
    p.stop()


def test_failed_update_restores_old_version():
    import zipfile
    from setup import setup_wizard as w
    d = Path(tempfile.mkdtemp())
    w.PAYLOAD, w.app_running = d / "p.zip", lambda: False
    def payload(text):
        with zipfile.ZipFile(w.PAYLOAD, "w") as z:
            z.writestr("JeaxLiveSubtitles.exe", text)
            z.writestr("_internal/a.txt", text)
    look = lambda: sorted((p.relative_to(d / "x").as_posix(), p.read_text()) for p in (d / "x").rglob("*") if p.is_file() and p.suffix != ".ps1")
    payload("1")
    w.install(d / "x", shortcuts=False)
    payload("2")
    with open(d / "x/_internal/a.txt"):                                            # kilitli dosya: taşınamaz
        try:
            w.install(d / "x", shortcuts=False)
            raise AssertionError
        except OSError:
            pass
    assert look() == [("JeaxLiveSubtitles.exe", "1"), ("_internal/a.txt", "1")]
    def stop(pct, _text):
        if pct > 40:
            raise OSError
    try:
        w.install(d / "x", shortcuts=False, progress=stop)
        raise AssertionError
    except OSError:
        pass
    assert look() == [("JeaxLiveSubtitles.exe", "1"), ("_internal/a.txt", "1")] and (d / "x/uninstall.ps1").exists()
    held = []
    def scan(pct, _text):                                                          # virüs tarayıcı yeni dosyayı bir an tutar
        if pct > 40:
            held.append(open(d / "x/JeaxLiveSubtitles.exe"))
            threading.Timer(.5, held[0].close).start()
            raise OSError
    try:
        w.install(d / "x", shortcuts=False, progress=scan)
        raise AssertionError
    except OSError:
        pass
    assert look() == [("JeaxLiveSubtitles.exe", "1"), ("_internal/a.txt", "1")]
    w.install(d / "x", shortcuts=False)
    assert look() == [("JeaxLiveSubtitles.exe", "2"), ("_internal/a.txt", "2")]
    (d / "x" / w.OLD).mkdir()                                                      # güncelleme sırasında kapatıldı: EXE yok
    (d / "x/JeaxLiveSubtitles.exe").rename(d / "x" / w.OLD / "JeaxLiveSubtitles.exe")
    assert w.install(d / "x", shortcuts=False) == d / "x/JeaxLiveSubtitles.exe"
    assert look() == [("JeaxLiveSubtitles.exe", "2"), ("_internal/a.txt", "2")]
    assert w._q("John\u2019s 'x' y") == "'John\u2019\u2019s ''x'' y'"
    shutil.rmtree(d / "x")                                                         # 1.0 öncesi ad: üstüne kurulur, eski EXE kalmaz
    (d / "x").mkdir()
    (d / "x/JeaxLive.exe").write_text("0")
    assert w.install(d / "x", shortcuts=False) == d / "x/JeaxLiveSubtitles.exe" and not (d / "x/JeaxLive.exe").exists()
    assert w.default_target().name == "JeaxLive"


def test_norwegian_pack_is_found():
    import io
    import json
    index = [{"from_code": a, "to_code": b, "package_version": "1.0", "links": [f"https://x/{a}_{b}"]} for a, b in (("nb", "en"), ("en", "de"))]
    real, engines._open = engines._open, lambda *a: io.BytesIO(json.dumps(index).encode())
    t, got = engines.LocalTranslator(Path(tempfile.mkdtemp())), []
    t._download = lambda url, pair, _progress: got.append((url, pair))
    try:
        t.install("no", "de", lambda pct: None)
    finally:
        engines._open = real
    assert got == [("https://x/nb_en", ("no", "en")), ("https://x/en_de", ("en", "de"))]


def test_hardware():
    assert cpu_model(2, 4000) == "tiny" and cpu_model(6, 16000) == "base"
    assert 1 <= detect().threads <= 4
    from jeaxlive import hardware as h
    real = h._nvidia, h._cuda_ready
    h._nvidia, h._cuda_ready = lambda: ("RTX 3060", 12288), lambda: False                # sürücü var, CUDA yok
    assert (detect().device, detect().recommended_model) == ("cpu", cpu_model(detect().cpu_cores, detect().total_ram_mb))
    h._cuda_ready = lambda: True
    assert (detect().device, detect().recommended_model) == ("cuda", "small")
    h._nvidia, h._cuda_ready = real


def test_translations_complete():
    """Koddaki Türkçe harfli her metin her dil dosyasında, aynı sayıda {} ile bulunmalı."""
    import ast
    keys = i18n.load("tr")
    assert all(k == v for k, v in keys.items())
    for code in config.LanguageCatalog().ui_languages:
        lines = (i18n.DIR / f"{code}.txt").read_text(encoding="utf-8").splitlines()
        assert len(lines) == len(keys) and all(lines), code
        for k, v in i18n.load(code).items():
            assert k.count("{}") == v.count("{}"), (code, k)
    root = config.RESOURCE_DIR
    for f in (root / "jeaxlive/ui.py", root / "jeaxlive/app.py", root / "setup/setup_wizard.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        used = {n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_"
                and isinstance(n.args[0], ast.Constant)}
        if f.parent.name == "jeaxlive":
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and isinstance(n.body[0], ast.Expr)}
            used |= {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                     and id(n) not in docs and set(n.value) & set("çğışöüÇĞİŞÖÜ")}
        assert used <= set(keys), used - set(keys)
    for m in config.LanguageCatalog().pack_sizes.values():
        assert m["label"] in keys


def test_overlay_position():
    from jeaxlive import overlay as o
    o.monitors = lambda: [(o.Rect(0, 0, 1920, 1080), o.Rect(0, 0, 1920, 1040)), (o.Rect(1920, 0, 1280, 720), o.Rect(1920, 0, 1280, 680))]
    ov = object.__new__(o.DualSubtitleOverlay)
    ov.cfg, ov.scale, ov.refresh = config.Config.load(), 1.0, lambda: None
    assert ov.rect(100) == (570, 900, 780, 100)                                    # varsayılan: alt orta
    assert ov.rect(200).y + 200 == 1000                                            # alttayken yukarı büyür
    ov.move_to(100, 50, 100)
    assert ov.rect(100) == (100, 50, 780, 100) and ov.rect(200).y == 50            # üstteyken aşağı büyür
    ov.move_to(575, 50, 100)
    assert ov.rect(100).x == 570                                                   # ortaya yapışır
    ov.move_to(2300, 600, 100)
    assert ov.rect(100) == (2300, 600, 780, 100)                                   # ikinci ekran
    for low, high in ((0, -1080), (1080, 0)):                                      # alt alta iki ekran: kenarda komşuya atlamaz
        for main in (low, high):
            o.monitors = lambda: [(o.Rect(0, y, 1920, 1080),) * 2 for y in sorted((low, high), key=lambda y: y != main)]
            ov.move_to(100, low - 80, 100)                                         # çoğu üst ekranda
            assert low - 101 <= ov.rect(100).y <= low - 100
            ov.move_to(100, low - 20, 100)                                         # çoğu alt ekranda
            assert ov.rect(100).y == low
    o.monitors = lambda: [(o.Rect(0, 0, 1366, 768), o.Rect(0, 0, 1366, 728))]
    r = ov.rect(100)
    assert 0 <= r.x and r.x + r.w <= 1366 and 0 <= r.y and r.y + r.h <= 768        # monitör çıkarılınca ekranda kalır
    ov.resize_to(9999)
    assert ov.rect(100).w == 1366


def test_long_caption_keeps_last_lines():
    import tkinter as tk
    from tkinter import font as tkfont
    from jeaxlive import overlay as o
    root = tk.Tk()
    root.withdraw()
    ov = object.__new__(o.DualSubtitleOverlay)
    ov.canvas, font = tk.Canvas(root), tkfont.Font(root, family="Segoe UI", size=-24)
    lines = lambda text: round((lambda b: b[3] - b[1])(ov.canvas.bbox(ov.canvas.create_text(0, 0, text=text, font=font, width=500))) / font.metrics("linespace"))
    for text in ("kısa", " ".join(f"sözcük{i}" for i in range(60)), "önceki cümle.\n" + "uzun " * 80 + "son", "これは長い字幕です。" * 30):
        tail = ov._tail(text, font, 500)
        assert text.endswith(tail) and lines(tail) == min(lines(text), o.MAX_LINES), tail
    root.destroy()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
