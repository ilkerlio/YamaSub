"""Eski Türkçe çeviriler: bu serinin terimleri daha önce nasıl çevrilmiş?

İki kaynak var: AniSub'un resmî API'si (kullanıcının ücretsiz token'ıyla) ve kullanıcının eklediği dosyalar.
Satırlar yalnızca sayılır ve sık geçen adlar LLM'e gösterilir, çıktıya kopyalanmaz.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pysubs2
import requests

from .sources import Media, SourceError
from .subs import SUB_EXTS, Cancelled, unix_lines
from .terms import fold

API = "https://anisub.co/api"
TOKEN_PAGE = "https://anisub.co/ayarlar/api"
ARCHIVES = {".zip", ".rar", ".7z"}
PAGES, MAX_DOWNLOADS = 4, 6
MAX_BYTES = 40_000_000  # indirilen dosya
MAX_FILES = 60  # paketten okunacak bölüm
CACHE_DAYS = 30
_SONG_OR_SIGN = re.compile(r"^(op|ed|insert)\b|open|ending|kara|şarkı|sark|song|lyric|sign|tabela|logo|kredi|credit", re.I)
_CREDIT = re.compile(r"www\.|https?:|\.com|çeviri(?:len|\s*:|\s+ve)|çevirmen|fansub|iyi seyirler|discord", re.I)


@dataclass
class OldSub:
    name: str
    translator: str
    lines: list[str] = field(default_factory=list)
    local: bool = False  # kullanıcının eklediği dosya


# --- dosya okuma ---

def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1254", "replace")  # eski Türkçe altyazıların çoğu


def _lines(data: bytes) -> list[str]:
    """Konuşma satırları. Şarkı sözü, tabela ve künye satırları alınmaz."""
    try:
        ssa = pysubs2.SSAFile.from_string(unix_lines(_decode(data)))
    except Exception:  # pysubs2 biçime göre farklı hatalar verir
        return []
    out = []
    for ev in ssa.events:
        if ev.is_comment or ev.is_drawing or _SONG_OR_SIGN.search(ev.style or ""):
            continue
        text = re.sub(r"\s+", " ", ev.plaintext).strip()
        if text and not _CREDIT.search(text):
            out.append(text)
    return out


def _spread(names: list[str]) -> list[str]:
    """Büyük pakette tüm bölümler yerine eşit aralıklı bir örnek."""
    names = sorted(names)
    step = max(1, -(-len(names) // MAX_FILES))
    return names[::step]


def _is_sub(name: str) -> bool:
    return Path(name).suffix.lower() in SUB_EXTS and "__MACOSX" not in name


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sizes = {i.filename: i.file_size for i in z.infolist() if _is_sub(i.filename)}
        return {n: z.read(n) for n in _spread([n for n, size in sizes.items() if size < 5_000_000])}


def _bsdtar() -> str | None:
    """macOS ve Windows'un kendi tar komutu RAR ve 7z de açar. Linux'ta bsdtar paketi gerekir."""
    windows = Path(os.environ.get("SystemRoot", ""), "System32", "tar.exe")  # Git kuruluysa öne GNU tar geçebiliyor
    for name in ("bsdtar", "tar", str(windows)):
        path = shutil.which(name)
        if path and "bsdtar" in subprocess.run([path, "--version"], capture_output=True, text=True).stdout:
            return path
    return None


def _unpack(data: bytes, suffix: str) -> dict[str, bytes]:
    tool = _bsdtar()
    if not tool:
        raise ValueError("RAR dosyasını açacak araç bulunamadı (bsdtar).")
    with tempfile.TemporaryDirectory() as folder:
        archive, out = Path(folder, "a" + suffix), Path(folder, "out")
        archive.write_bytes(data)
        out.mkdir()
        patterns = [x for ext in sorted(SUB_EXTS) for e in (ext, ext.upper()) for x in ("--include", "*" + e)]
        subprocess.run([tool, "-xf", str(archive), "-C", str(out), *patterns], capture_output=True, timeout=120)
        files = {str(p.relative_to(out)): p for p in out.rglob("*")
                 if p.is_file() and not p.is_symlink() and _is_sub(p.name)}
        return {n: files[n].read_bytes() for n in _spread(list(files))}


def read(data: bytes, name: str, translator: str = "", local: bool = False) -> OldSub:
    """Tek altyazı dosyası veya .zip/.rar/.7z paketi."""
    suffix = ".zip" if data[:2] == b"PK" else ".rar" if data[:4] == b"Rar!" else \
        ".7z" if data[:6] == b"7z\xbc\xaf\x27\x1c" else ""
    try:
        files = _unzip(data) if suffix == ".zip" else _unpack(data, suffix) if suffix else {name: data}
    except (zipfile.BadZipFile, subprocess.SubprocessError, OSError, RuntimeError) as exc:
        raise ValueError(f"{name} açılamadı.") from exc
    lines = [line for content in files.values() for line in _lines(content)]
    if not lines:
        raise ValueError(f"{name} içinde okunabilir altyazı yok.")
    return OldSub(name, translator or name, lines, local)


# --- AniSub ---

def _get(url: str, token: str, http, **params) -> dict:
    r = http.get(url, params=params or None, timeout=30,
                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    if r.status_code != 200:
        reason = {401: "token geçersiz", 429: "günlük istek sınırı doldu"}
        raise SourceError(f"AniSub: {reason.get(r.status_code, f'HTTP {r.status_code}')}")
    return r.json()


def _listing(answer: dict) -> tuple[list[dict], int]:
    """(kayıtlar, sayfa sayısı). Canlı API listeyi belgesindekinden bir kat içeride veriyor, ikisi de kabul edilir."""
    body = answer.get("data")
    inner = body if isinstance(body, dict) else answer
    meta = inner.get("meta") or answer.get("meta") or {}
    items = inner.get("data") or []
    return [i for i in items if isinstance(i, dict) and "subtitle_id" in i], int(meta.get("last_page") or 1)


def check_token(token: str, http=requests) -> str:
    """Token'ı dener, kullanıcı adını döner."""
    data = _get(f"{API}/me", token, http).get("data") or {}
    user = data.get("user", data)
    return str(user.get("display_name") or user.get("user_name") or "hesap")


def _same_anime(item: dict, media: Media | None, titles: list[str]) -> bool:
    info = item.get("media_info") or {}
    if media and info.get("media_anilist_id"):
        return int(info["media_anilist_id"]) == media.id
    return fold(str(info.get("title_romaji") or "")) in {fold(t) for t in titles}


def search(titles: list[str], media: Media | None, token: str, http=requests,
           cancelled: Callable[[], bool] = lambda: False) -> list[dict]:
    """Serinin insan çevirisi Türkçe altyazıları. Yapay zekâ çevirileri kanıt sayılmaz."""
    found: dict[int, dict] = {}
    for title in titles[:3]:
        for page in range(1, PAGES + 1):
            if cancelled():
                raise Cancelled()
            items, pages = _listing(_get(f"{API}/subtitles", token, http, q=title, page=page, per_page=50,
                                         sort="downloads"))
            for item in items:
                if str(item.get("subtitle_language", "")).lower() in ("türkçe", "turkce") \
                        and not item.get("is_ai_translated") and _same_anime(item, media, titles):
                    found[int(item["subtitle_id"])] = item
            if page >= pages:
                break
        if found:
            break
    return list(found.values())


def _translator(item: dict) -> str:
    who = item.get("subtitle_translator") or (item.get("uploader") or {}).get("display_name") or "bilinmiyor"
    return re.sub(r"\s+", " ", str(who)).strip()


def choose(items: list[dict], count: int = MAX_DOWNLOADS) -> list[dict]:
    """Farklı çevirmenlerden, paketlere öncelik vererek seçer: tek ekibin tercihi sonucu belirlemesin."""
    items = sorted(items, key=lambda i: (str(i.get("content_type", "")).strip().lower() != "paket",
                                         -int(i.get("downloads_count") or 0)))
    picked, seen = [], Counter()
    for turn in range(count):  # önce her ekipten bir, sonra ikinci dosyalar
        for item in items:
            who = fold(_translator(item))
            if len(picked) < count and seen[who] == turn and item not in picked:
                picked.append(item)
                seen[who] += 1
    return picked


def download(item: dict, token: str, http=requests) -> OldSub:
    """Uygulamalar için olan adres kullanılır, indirme token sahibinin hesabına yazılır."""
    info = _get(f"{API}/integrations/subtitles/{int(item['subtitle_id'])}/download", token, http).get("data") or {}
    info = info.get("data", info) if isinstance(info, dict) else {}
    url = str(info.get("download_url") or "")
    if not url.startswith("https://") or int(info.get("file_size") or 0) > MAX_BYTES:
        raise ValueError("indirme adresi alınamadı")
    r = http.get(url, timeout=60)  # token başka sunucuya gönderilmez
    if r.status_code != 200 or len(r.content) > MAX_BYTES:
        raise ValueError(f"indirilemedi (HTTP {r.status_code})")
    return read(r.content, str(info.get("filename") or item["subtitle_id"]), _translator(item))


# --- seri başına saklanan satırlar ---

class Library:
    """Her serinin eski çeviri satırları bilgisayarda tutulur, sonraki bölümlerde yeniden indirilmez."""

    def __init__(self, folder: Path):
        self.folder = folder

    def _path(self, key: str) -> Path:
        return self.folder / f"{hashlib.sha256(key.encode()).hexdigest()[:16]}.json"

    def load(self, key: str) -> tuple[list[OldSub], float]:
        """(altyazılar, son AniSub araması)"""
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
            return [OldSub(**s) for s in data["subs"]], float(data["searched"])
        except (OSError, ValueError, KeyError, TypeError):
            return [], 0.0

    def save(self, key: str, subs: list[OldSub], searched: float) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._path(key).write_text(json.dumps({"searched": searched, "subs": [asdict(s) for s in subs]},
                                              ensure_ascii=False), encoding="utf-8")

    def add_files(self, key: str, paths: list[str]) -> list[OldSub]:
        """Kullanıcının elindeki eski çeviriler. Aynı adlı dosya yenilenir."""
        new = [read(Path(p).read_bytes(), Path(p).name, local=True) for p in paths]
        subs, searched = self.load(key)
        names = {s.name for s in new}
        self.save(key, [s for s in subs if not (s.local and s.name in names)] + new, searched)
        return new


def collect(library: Library | None, keys: list[str], titles: list[str], media: Media | None, token: str,
            progress: Callable[[int, str], None], cancelled: Callable[[], bool],
            http=requests) -> tuple[list[OldSub], list[str]]:
    """Serinin eski çevirileri ve uyarılar. AniSub'a seri başına ayda bir bakılır.

    keys: serinin kimliği ve kullanıcının yazdığı ad. Dosyalar AniList kaydı bulunmadan eklenmiş olabilir.
    """
    key = keys[0]
    subs, searched = library.load(key) if library and key else ([], 0.0)
    if library:
        names = {s.name for s in subs}
        subs += [s for k in keys[1:] if k and k != key for s in library.load(k)[0] if s.local and s.name not in names]
    if not token or not titles or time.time() - searched < CACHE_DAYS * 86400:
        return subs, []
    warnings, fetched = [], []
    try:
        progress(0, "AniSub'da eski Türkçe çeviriler aranıyor…")
        items = choose(search(titles, media, token, http, cancelled))
        for n, item in enumerate(items):
            if cancelled():
                raise Cancelled()
            progress(100 * (n + 1) // (len(items) + 1), f"Eski çeviri okunuyor: {_translator(item)}")
            try:
                fetched.append(download(item, token, http))
            except ValueError as exc:
                warnings.append(f"AniSub'daki bir altyazı okunamadı: {exc}")
    except (SourceError, requests.RequestException) as exc:
        text = str(exc) if isinstance(exc, SourceError) else "AniSub'a bağlanılamadı."
        return subs + fetched, warnings + [text]
    subs = [s for s in subs if s.local] + fetched
    if library and key:
        library.save(key, subs, time.time())
    return subs, warnings


# --- sık geçen adlar ---

_TOKEN = re.compile(r"([^\W\d_]+(?:-[^\W\d_]+)*)(['’][^\W\d_]+)?|([.!?…:\"“”–—,;()])")


def _names(line: str) -> list[str]:
    """Satırdaki büyük harfle yazılmış söz öbekleri. Cümle başındaki tek kelime ad sayılmaz."""
    out: list[str] = []
    run: list[str] = []
    opening = at_start = True

    def close() -> None:
        whole = run if len(run) > 1 or not at_start else []
        inner = run[1:] if at_start else []  # "Ben Korsanlar Kralı" -> "Korsanlar Kralı"
        out.extend(" ".join(r[:4]) for r in (whole, inner) if r)
        run.clear()

    for m in _TOKEN.finditer(line):
        word, suffix, mark = m.groups()
        if word and word[0].isupper() and (len(word) == 1 or not word.isupper()):
            if not run:
                at_start = opening
            run.append(word)
            if suffix:  # Kralı'nı: ek burada biter
                close()
        elif run:
            close()
        opening = bool(mark) and mark not in ",;"
    if run:
        close()
    return out


def phrases(subs: list[OldSub], known: list[str] = (), limit: int = 120, least: int = 3) -> list[str]:
    """Eski çevirilerde sık geçen adlar: "Şeytan Meyvesi (12)".

    LLM, listede olmasaydı aklına gelmeyecek yerleşik karşılıkları buradan görür. Karakter adları (known) atlanır.
    """
    count = Counter(name for sub in subs for line in sub.lines for name in _names(line))
    skip = {fold(w) for name in known for w in [name, *name.split()]}
    out: list[tuple[str, int]] = []
    for p, n in count.most_common():
        inside = any(longer.endswith(" " + p) and count[longer] >= n for longer, _ in out)  # "Meyvesi"
        if n >= least and fold(p) not in skip and not inside:
            out.append((p, n))
    return [f"{p} ({n})" for p, n in out[:limit]]
