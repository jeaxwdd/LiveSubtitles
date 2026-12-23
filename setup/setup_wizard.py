"""JeaxLiveSubtitles kurulum sihirbazı. Uygulama (payload.zip) bu EXE'nin içine gömülüdür; tek dosya yeter.

Yönetici izni istemez, yalnızca geçerli kullanıcıya kurar.
Sessiz kurulum: JeaxLiveSubtitles-Setup.exe --silent [--dir KLASÖR] [--no-shortcuts]
"""
from __future__ import annotations

import argparse
import ctypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import winreg
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jeaxlive import __version__ as VERSION
from jeaxlive.i18n import _, set_language

APP_NAME, EXE_NAME = "JeaxLiveSubtitles", "JeaxLiveSubtitles.exe"
OLD_NAME = "JeaxLive"  # 1.0 öncesi ad; klasör ve kayıt anahtarı hâlâ bu: güncelleme eskisinin üstüne kurulsun
MUTEX = "JeaxLive-SingleInstance"
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{OLD_NAME}"
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent / "build"))
PAYLOAD, ICON = HERE / "payload.zip", HERE / "icon.ico"
# 0.1 sürümünün ve bu sürümün kurduğu öğeler; güncelleme ve kaldırma yalnızca bunlara dokunur.
OLD = ".eski"  # güncelleme bitene kadar önceki sürüm burada durur
OWNED = [EXE_NAME, OLD_NAME + ".exe", "_internal", "assets", "config.json", "languages.json", "uninstall.bat", "uninstall.ps1"]

# Uygulamanın paletiyle aynı (widgets.py numpy ister; kurulum dosyası büyümesin diye buradan alınmıyor).
BG, CARD, SOFT, HOVER, ACCENT, INK, FG, DIM = "#1d1a29", "#282438", "#3a3550", "#4a4466", "#ffd65a", "#1d1a29", "#f4f1fb", "#b3adc8"


def default_target() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Programs" / OLD_NAME


def app_running() -> bool:
    k32 = ctypes.windll.kernel32
    k32.OpenMutexW.restype = ctypes.c_void_p
    handle = k32.OpenMutexW(0x00100000, False, MUTEX)
    if handle:
        k32.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle)


def _q(value) -> str:
    """PowerShell tek tırnaklı dizgi (yolda kesme işareti olabilir; PowerShell kıvrık olanları da tırnak sayar)."""
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", str(value)) + "'"


def _powershell(script: str) -> None:
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                       capture_output=True, encoding="oem", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:300] or "PowerShell hatası")


# GetFolderPath, OneDrive'a taşınmış masaüstünü de doğru bulur.
_LINKS = "@([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))"


def _uninstaller(target: Path) -> str:
    exe = target / EXE_NAME
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        "Set-Location $env:TEMP",
        f"Get-Process {_q(APP_NAME)} | Where-Object {{ $_.Path -eq {_q(exe)} }} | Stop-Process -Force",
        "Start-Sleep -Milliseconds 800",
    ]
    lines += [f"Remove-Item -LiteralPath {_q(target / name)} -Recurse -Force" for name in (*OWNED, OLD)]
    # Klasörde kullanıcının başka dosyası varsa klasör kalır.
    lines.append(f"if (-not (Get-ChildItem -LiteralPath {_q(target)} -Force)) {{ Remove-Item -LiteralPath {_q(target)} -Force }}")
    # Kısayollar ve Uygulamalar kaydı yalnızca bu klasörü gösteriyorsa silinir: başka klasördeki kurulum bozulmasın.
    key = _q("HKCU:" + chr(92) + UNINSTALL_KEY)
    lines += [f"if ((Get-ItemProperty -Path {key}).InstallLocation -eq {_q(target)}) {{",
              f"  foreach ($d in {_LINKS}) {{ Remove-Item -LiteralPath (Join-Path $d {_q(APP_NAME + '.lnk')}) -Force }}",
              f"  Remove-Item -Path {key} -Recurse -Force", "}"]
    return "\r\n".join(lines) + "\r\n"


def _foreign(target: Path) -> bool:
    """Dolu ve bizim olmayan klasör. Yarıda kesilen güncellemede EXE yoktur ama OLD durur: o klasör bizimdir."""
    return target.exists() and any(target.iterdir()) and not any((target / n).exists() for n in (EXE_NAME, OLD_NAME + ".exe", OLD))


def _restore(target: Path, had: list[str], moved: list[str]) -> None:
    """Yarım kalan güncellemeyi geri alır. Virüs tarayıcı yeni dosyayı kısa süre tutabilir: birkaç kez denenir."""
    old = target / OLD
    for _try in range(10):
        try:
            for name in OWNED:
                new, saved = target / name, old / name
                if name in had and not (name in moved and saved.exists()):
                    continue  # hiç taşınmadı veya geri konuldu
                shutil.rmtree(new, ignore_errors=True) if new.is_dir() else new.unlink(missing_ok=True)
                if name in moved:
                    saved.rename(new)
            return shutil.rmtree(old, ignore_errors=True)
        except OSError:
            time.sleep(.2)  # yine olmazsa önceki sürüm OLD'da kalır


def install(target: Path, shortcuts: bool = True, progress=lambda pct, text: None) -> Path:
    target = target.expanduser().absolute()
    if _foreign(target):
        target = target / APP_NAME  # dolu bir klasör seçildiyse dosyaları içine saçma
        if _foreign(target):
            raise RuntimeError(_("Klasör boş değil: {}", target))
    if app_running():
        raise RuntimeError(_("JeaxLiveSubtitles açık. Uygulamayı kapatıp yeniden deneyin."))

    progress(0, _("Dosyalar kopyalanıyor…"))
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(PAYLOAD) as z:
        infos = z.infolist()
        need = sum(i.file_size for i in infos)
        if shutil.disk_usage(target).free < need + 50_000_000:
            raise RuntimeError(_("Diskte yeterli yer yok ({} MB gerekli).", need // 1_000_000 + 50))
        old = target / OLD
        shutil.rmtree(old, ignore_errors=True)
        old.mkdir(exist_ok=True)
        had, moved = [n for n in OWNED if (target / n).exists()], []
        try:
            for name in had:  # eski sürümün dosyaları yenisiyle karışmasın
                (target / name).rename(old / name)
                moved.append(name)
            done = 0
            for info in infos:
                z.extract(info, target)
                done += info.file_size
                progress(done * 90 // need, _("Dosyalar kopyalanıyor…"))
        except BaseException:  # yarım kalırsa önceki sürüm geri gelir
            _restore(target, had, moved)
            raise
        shutil.rmtree(old, ignore_errors=True)

    exe = target / EXE_NAME
    progress(92, _("Kısayollar oluşturuluyor…"))
    # BOM: Windows PowerShell 5.1 Türkçe karakterli yolları ancak böyle doğru okur.
    (target / "uninstall.ps1").write_text(_uninstaller(target), encoding="utf-8-sig", newline="")
    if shortcuts:  # önce kayıt: kısayol oluşturulamazsa da uygulama kaldırılabilsin
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            for name, value in (
                    ("DisplayName", APP_NAME), ("DisplayVersion", VERSION), ("Publisher", "JeaxTech"),
                    ("DisplayIcon", str(exe)), ("InstallLocation", str(target)),
                    ("UninstallString", f'powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{target / "uninstall.ps1"}"')):
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
            for name, value in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", need // 1024)):
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
        _powershell(
            "$ErrorActionPreference='Stop'; $ws = New-Object -ComObject WScript.Shell; "
            f"foreach ($d in {_LINKS}) {{ $s = $ws.CreateShortcut((Join-Path $d {_q(APP_NAME + '.lnk')})); "
            f"$s.TargetPath = {_q(exe)}; $s.WorkingDirectory = {_q(target)}; $s.IconLocation = {_q(exe)}; $s.Save(); "
            # eski adlı kısayol yalnızca bu kurulumu gösteriyorsa silinir
            f"$o = Join-Path $d {_q(OLD_NAME + '.lnk')}; if ((Test-Path -LiteralPath $o) -and $ws.CreateShortcut($o).TargetPath -eq {_q(target / (OLD_NAME + '.exe'))}) {{ Remove-Item -LiteralPath $o }} }}")
    progress(100, _("Kurulum tamamlandı"))
    return exe


class SetupUI:
    def __init__(self) -> None:
        self.root = tk.Tk()
        s = self.root.winfo_fpixels("1i") / 96
        w, h = int(560 * s), int(370 * s)
        self.root.geometry(f"{w}x{h}+{(self.root.winfo_screenwidth() - w) // 2}+{(self.root.winfo_screenheight() - h) // 3}")
        self.root.title(f"{APP_NAME} {VERSION}")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)
        if ICON.exists():
            self.root.iconbitmap(default=str(ICON))
        self.target = tk.StringVar(value=str(default_target()))
        self.launch = tk.BooleanVar(value=True)
        self.events: queue.SimpleQueue = queue.SimpleQueue()
        self.busy = False
        self.root.protocol("WM_DELETE_WINDOW", lambda: self.busy or self.root.destroy())

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=CARD, borderwidth=0)
        tk.Label(self.root, text=APP_NAME, bg=BG, fg=FG, font=("Bahnschrift", 22)).pack(anchor="w", padx=24, pady=(20, 2))
        tk.Label(self.root, text=_("Canlı çeviri ve çift altyazı") + "\n" + _("Yönetici izni gerekmez."), justify="left", bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(anchor="w", padx=24)
        card = tk.Frame(self.root, bg=CARD, padx=16, pady=12)
        card.pack(fill="x", padx=24, pady=14)
        tk.Label(card, text=_("Kurulum klasörü"), bg=CARD, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", pady=(6, 8))
        tk.Entry(row, textvariable=self.target, bg=SOFT, fg=FG, insertbackground=FG, relief="flat",
                 font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True, ipady=5)
        self._button(row, _("Gözat…"), self.browse).pack(side="left", padx=(8, 0))
        tk.Checkbutton(card, text=_("Kurulum bitince uygulamayı aç"), variable=self.launch, bg=CARD, fg=FG, selectcolor=BG,
                       activebackground=CARD, activeforeground=FG, font=("Segoe UI", 9)).pack(anchor="w")
        self.bar = ttk.Progressbar(self.root, maximum=100)
        self.bar.pack(fill="x", padx=24)
        self.status = tk.Label(self.root, bg=BG, fg=DIM, font=("Segoe UI", 9))
        self.status.pack(anchor="w", padx=24, pady=(4, 0))
        btns = tk.Frame(self.root, bg=BG)
        btns.pack(fill="x", padx=24, pady=(6, 14))
        self.btn = self._button(btns, _("Kur"), self.start, ACCENT)
        self.btn.pack(side="left")
        self.cancel = self._button(btns, _("Vazgeç"), self.root.destroy)
        self.cancel.pack(side="left", padx=10)

    def _button(self, parent, text, cmd, bg=SOFT):
        return tk.Button(parent, text=text, command=cmd, bg=bg, fg=INK if bg == ACCENT else FG, relief="flat", padx=20, pady=6,
                         activebackground="#ffe48f" if bg == ACCENT else HOVER, activeforeground=INK if bg == ACCENT else FG, disabledforeground=DIM, font=("Segoe UI", 10))

    def browse(self) -> None:
        if d := filedialog.askdirectory(initialdir=str(Path(self.target.get()).parent)):
            self.target.set(str(Path(d) / APP_NAME) if Path(d).name != APP_NAME else str(Path(d)))

    def start(self) -> None:
        if not self.target.get().strip():
            return
        self._set_busy(True)
        target = Path(self.target.get().strip())

        def work():
            try:
                self.events.put(("done", install(target, progress=lambda p, t: self.events.put(("progress", (p, t))))))
            except PermissionError as e:
                self.events.put(("error", _("Dosyaya yazılamadı. Başka bir klasör seçin.") + f"\n\n{e}"))
            except Exception as e:
                self.events.put(("error", str(e)))
        threading.Thread(target=work, daemon=True).start()
        self.poll()

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        for b in (self.btn, self.cancel):
            b.configure(state="disabled" if busy else "normal")

    def poll(self) -> None:
        while not self.events.empty():
            kind, value = self.events.get()
            if kind == "progress":
                self.bar["value"] = value[0]
                self.status.configure(text=value[1])
            elif kind == "error":
                self._set_busy(False)
                self.bar["value"] = 0
                self.status.configure(text=_("Kurulum tamamlanamadı"))
                messagebox.showerror(APP_NAME, _("Kurulum tamamlanamadı") + f"\n\n{value}")
                return
            else:
                if self.launch.get():
                    try:
                        launch(value)
                    except OSError as e:  # ör. virüs koruması engelledi: sihirbaz kapanamaz hâlde kalmasın
                        messagebox.showerror(APP_NAME, str(e))
                messagebox.showinfo(APP_NAME, _("Kurulum tamamlandı"))
                self.root.destroy()
                return
        self.root.after(50, self.poll)


def launch(exe: Path) -> None:
    # Onefile kurulumun geçici klasör değişkenleri uygulamaya geçmesin.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI", "TCL_LIBRARY", "TK_LIBRARY"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--silent", action="store_true")
    p.add_argument("--dir", type=Path, default=default_target())
    p.add_argument("--no-shortcuts", action="store_true")
    args = p.parse_args()
    set_language("auto")
    if args.silent:
        try:
            install(args.dir, shortcuts=not args.no_shortcuts)
            return 0
        except Exception as e:
            if sys.stderr:
                print(e, file=sys.stderr)
            return 1
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    SetupUI().root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
