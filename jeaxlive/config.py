"""config.json (varsayılanlar) + kullanıcı ayarları (~/.jeaxlive/config.user.json)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict

APP_DIR = Path(os.environ.get("JEAXLIVE_DIR", Path.home() / ".jeaxlive"))
APP_DIR.mkdir(parents=True, exist_ok=True)
USER_PATH = APP_DIR / "config.user.json"

# PyInstaller'da veri dosyaları _MEIPASS altındadır, kaynak modda proje kökünde.
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def asset(name: str) -> Path | None:
    p = RESOURCE_DIR / "assets" / name
    return p if p.exists() else None


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _clean(user: Dict[str, Any], default: Dict[str, Any]) -> Dict[str, Any]:
    """Türü varsayılana uymayan değerleri atar: elle bozulan tek satır uygulamayı açılmaz yapmasın."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    out = {}
    for k, v in user.items():
        d = default.get(k)
        if isinstance(d, dict):
            if isinstance(v, dict):
                out[k] = _clean(v, d)
        elif k not in default or type(v) is type(d) or number(v) and (d is None or number(d)):
            out[k] = v
    return out


def _read_user() -> Dict[str, Any]:
    try:
        data = json.loads(USER_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        raise ValueError("ayar dosyası nesne değil")
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as e:
        # Bozuk ayar dosyası uygulamanın açılmasını engellemesin; incelenebilsin diye saklanır.
        print(f"[config] kullanıcı ayarları okunamadı: {e}")
        try:
            os.replace(USER_PATH, USER_PATH.with_suffix(".bad"))
        except OSError:
            pass
        return {}


class Config:
    def __init__(self, data: Dict[str, Any], user: Dict[str, Any] | None = None):
        self._user = _clean(user or {}, data)
        self._d = _deep_merge(data, self._user)

    @classmethod
    def load(cls) -> "Config":
        return cls(json.loads((RESOURCE_DIR / "config.json").read_text(encoding="utf-8")), _read_user())

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self._d
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def update(self, values: Dict[str, Any]) -> None:
        """Yalnızca bellekte değiştirir (sürükleme sırasında diske yazmamak için). Noktalı yol her derinlikte geçerli."""
        for path, value in values.items():
            patch: Any = value
            for part in reversed(path.split(".")):
                patch = {part: patch}
            self._user = _deep_merge(self._user, patch)
            self._d = _deep_merge(self._d, patch)

    def save_user(self, **overrides: Any) -> None:
        """Değişiklikleri uygular ve diske yazar. Yalnızca UI thread'inden çağrılır."""
        self.update(overrides)
        tmp = USER_PATH.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._user, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, USER_PATH)  # atomik: yarım yazılmış dosya kalmaz
        except OSError as e:
            print(f"[config] kaydedilemedi: {e}")


class LanguageCatalog:
    def __init__(self) -> None:
        d = json.loads((RESOURCE_DIR / "languages.json").read_text(encoding="utf-8"))
        self.ui_languages: Dict[str, str] = d["ui_languages"]
        self.subtitle_languages: Dict[str, str] = d["subtitle_languages"]
        self.pack_sizes: Dict[str, Dict[str, Any]] = d["offline_pack_sizes"]
