"""Donanım algılama ve model seçimi. PowerShell açmaz: registry/WinAPI ile anında sonuç verir."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import winreg
from ctypes import wintypes
from dataclasses import dataclass

import psutil


@dataclass
class HardwareProfile:
    cpu_name: str
    cpu_cores: int           # fiziksel
    total_ram_mb: int
    gpu_name: str
    vram_mb: int             # yalnızca NVIDIA
    device: str              # "cpu" | "cuda"
    compute_type: str
    recommended_model: str

    @property
    def threads(self) -> int:
        """ASR thread sayısı. 4'ten fazlası ölçümde kazandırmıyor; kalan çekirdekler oyuna/videoya kalır."""
        return max(1, min(4, max(2, self.cpu_cores // 2), os.cpu_count() or 1))


def _cpu_name() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except OSError:
        return "CPU"


class _DisplayDevice(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32), ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD), ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


def _gpu_names() -> list[str]:
    names, i = [], 0
    while True:
        dev = _DisplayDevice()
        dev.cb = ctypes.sizeof(dev)
        if not ctypes.windll.user32.EnumDisplayDevicesW(None, i, ctypes.byref(dev), 0):
            return names
        if dev.DeviceString not in names:
            names.append(dev.DeviceString)
        i += 1


def _nvidia() -> tuple[str, int]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return "", 0
    try:
        out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip().splitlines()
        name, mem = out[0].rsplit(",", 1)
        return name.strip(), int(mem)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return "", 0


def _cuda_ready() -> bool:
    """CUDA 12 kurulu mu? Sürücü tek başına yetmez; bakılmazsa kullanılamayacak model de indiriliyordu."""
    try:
        return bool(ctypes.WinDLL("cublas64_12.dll", winmode=0))  # winmode=0: CTranslate2 gibi PATH'te de arar
    except OSError:
        return False


def cpu_model(cores: int, ram_mb: int) -> str:
    return "base" if cores >= 4 and ram_mb >= 7000 else "tiny"


def detect() -> HardwareProfile:
    cores = psutil.cpu_count(logical=False) or max(1, (os.cpu_count() or 2) // 2)
    ram = psutil.virtual_memory().total // (1024 * 1024)
    gpu, vram = _nvidia()
    # CTranslate2 GPU'da yalnızca CUDA destekler; diğer sistemlerde CPU int8 kullanılır.
    device, compute, model = "cpu", "int8", cpu_model(cores, ram)
    if vram >= 2500 and _cuda_ready():
        device, compute, model = "cuda", "int8_float16", "small" if vram >= 5500 else "base"
    return HardwareProfile(_cpu_name(), cores, ram, gpu or ", ".join(_gpu_names()) or "—",
                           vram, device, compute, model)


def set_working(on: bool) -> None:
    """Çevirirken öne geç, dururken geri çekil.

    İşlemci doluyken düşük öncelik cümle süresini iki katına çıkarıyordu (ölçüldü). İş kısa patlamalardan
    oluşur ve thread sayısı sınırlıdır; toplam işlemci payı küçük kalır.
    """
    try:
        psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS if on else psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except psutil.Error:
        pass


def ram_usage_mb() -> int:
    return psutil.Process().memory_info().rss // (1024 * 1024)
