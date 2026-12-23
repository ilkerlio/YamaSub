"""Ses tanıma modelini indirir: ilerlemeyi gösterir, durdurulabilir ve kaldığı yerden sürer.

faster-whisper'ın kendi indiricisi ilerleme göstermediği için program donmuş gibi görünüyordu.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Callable
from pathlib import Path

import requests

from . import config
from .subs import Cancelled

HUB = "https://huggingface.co"
NEEDED = ("config.json", "model.bin", "tokenizer.json")
WANTED = (*NEEDED, "preprocessor_config.json", "vocabulary.json", "vocabulary.txt")
CHUNK = 1 << 18
RETRIES = 6
MB = 1_000_000


def _complete(folder: Path) -> bool:
    return all((folder / name).exists() for name in NEEDED)


def _repo(name: str) -> str:
    if "/" in name:
        return name
    from faster_whisper.utils import _MODELS

    if name not in _MODELS:
        raise ValueError(f"'{name}' adlı ses modeli yok. Ayarlardan listedeki bir modeli seç.")
    return _MODELS[name]


def _already_downloaded(name: str) -> Path | None:
    """faster-whisper'ın önbelleğinde tamamlanmış bir kopya varsa yeniden indirilmez."""
    from faster_whisper.utils import download_model

    try:
        folder = Path(download_model(name, local_files_only=True))
    except Exception:  # önbellekte yok
        return None
    return folder if _complete(folder) else None


def _file_list(repo: str, http) -> list[dict]:
    r = http.get(f"{HUB}/api/models/{repo}/tree/main", timeout=(15, 30))
    if r.status_code != 200:
        raise ValueError(f"Ses modeli bulunamadı: {repo} (HTTP {r.status_code}).")
    files = [f for f in r.json() if f.get("path") in WANTED]
    if not set(NEEDED) <= {f["path"] for f in files}:
        raise ValueError(f"{repo} bu programla kullanılabilecek bir ses modeli değil.")
    return files


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def ensure_model(name: str, progress: Callable[[int, str], None], cancelled: Callable[[], bool],
                 http=requests, sleep=time.sleep) -> str:
    """Modelin klasörünü döner, bilgisayarda yoksa önce indirir."""
    if Path(name).is_dir():
        return name
    repo = _repo(name)
    folder = config.config_path().parent / "modeller" / repo.replace("/", "--")
    if _complete(folder):
        return str(folder)
    cached = _already_downloaded(name)
    if cached:
        return str(cached)

    progress(0, "Ses tanıma modeli aranıyor…")
    try:
        files = _file_list(repo, http)
    except requests.RequestException:
        raise ValueError("Ses modeli indirilemedi: internet bağlantısı kurulamadı.") from None
    folder.mkdir(parents=True, exist_ok=True)
    total = sum(f["size"] for f in files)
    parts = {f["path"]: folder / (f["path"] + ".part") for f in files}
    have = sum((folder / p).stat().st_size if (folder / p).exists() else part.stat().st_size if part.exists() else 0
               for p, part in parts.items())
    if shutil.disk_usage(folder).free < total - have + 200 * MB:
        raise ValueError(f"Ses modeli için diskte yaklaşık {(total - have) / MB:.0f} MB boş yer gerekiyor.")

    begin, at_begin, shown = time.monotonic(), have, 0.0

    def show(force: bool = False) -> None:
        nonlocal shown
        now = time.monotonic()
        if force or now - shown > 0.3:
            shown = now
            speed = (have - at_begin) / MB / max(0.5, now - begin)
            progress(min(99, 100 * have // total),
                     f"Ses modeli indiriliyor (yalnızca ilk seferde): {have / MB:.0f}/{total / MB:.0f} MB, "
                     f"{speed:.1f} MB/sn")

    show(True)
    for f in files:
        target, part = folder / f["path"], parts[f["path"]]
        if target.exists():
            continue
        failures = 0
        while (done := part.stat().st_size if part.exists() else 0) < f["size"]:
            if cancelled():
                raise Cancelled()
            try:
                with http.get(f"{HUB}/{repo}/resolve/main/{f['path']}", stream=True, timeout=(15, 30),
                              headers={"Range": f"bytes={done}-"} if done else {}) as r:
                    if done and r.status_code == 200:  # sunucu devam etmeyi desteklemedi, baştan başla
                        have -= done
                        done = 0
                    elif r.status_code not in (200, 206):
                        raise requests.HTTPError(f"HTTP {r.status_code}")
                    with open(part, "ab" if done else "wb") as out:
                        for block in r.iter_content(CHUNK):
                            if cancelled():
                                raise Cancelled()
                            out.write(block)
                            have += len(block)
                            failures = 0
                            show()
            except (requests.RequestException, OSError) as exc:
                if isinstance(exc, OSError) and not isinstance(exc, requests.RequestException):
                    raise ValueError(f"Ses modeli diske yazılamadı: {exc}") from exc
                failures += 1
                if failures >= RETRIES:
                    raise ValueError("Ses modeli indirilemedi, bağlantı sürekli kesiliyor. İnen kısım saklandı, "
                                     "yeniden denersen kaldığı yerden devam eder.") from None
                progress(min(99, 100 * have // total), f"Bağlantı kesildi, yeniden deneniyor ({failures})…")
                for _ in range(min(20, 2 ** failures)):
                    if cancelled():
                        raise Cancelled() from None
                    sleep(1)
        expected = (f.get("lfs") or {}).get("oid")
        if part.stat().st_size != f["size"] or (expected and _sha256(part) != expected):
            part.unlink()
            raise ValueError("İnen ses modeli bozuk çıktı ve silindi. Yeniden dene.")
        part.replace(target)
    return str(folder)
