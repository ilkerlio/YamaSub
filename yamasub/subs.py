"""Altyazı belgesi: okuma, yazma ve satır işlemleri (.srt, .ass, .ssa, .vtt)."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

import pysubs2

from . import style
from .romaji import only_english
from .style import SONG_BOTTOM, SONG_TOP, Look

SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt"}
MEDIA_EXTS = {".mkv", ".mp4", ".webm", ".avi", ".mov", ".m4v", ".ts", ".mp3", ".wav", ".m4a", ".flac", ".ogg"}
_LEADING_TAGS = re.compile(r"^(?:\{[^}]*\})+")


class Cancelled(Exception):
    """Kullanıcı işi durdurdu."""


@dataclass
class Cue:
    start: int  # milisaniye
    end: int
    source: str
    target: str = ""
    event: int = -1  # asıl dosyadaki satırın sırası, stil ve konumu korumak için
    song: str = ""  # şarkı sözüyse "op" (opening) veya "ed" (ending)
    romaji: str = ""  # şarkı sözünün Latin harfli yazımı, ekranın üstünde görünür
    speaker: str = ""
    tone: str = ""
    sign: str = ""  # bu zaman aralığı boyunca ayrıca gösterilecek tabela


@dataclass
class Document:
    cues: list[Cue] = field(default_factory=list)
    original: pysubs2.SSAFile | None = None
    gaps: list[tuple[int, int]] = field(default_factory=list)  # ses var ama yazısı çıkmadı, ms
    profiles: dict[str, str] = field(default_factory=dict)


def unix_lines(text: str) -> str:
    """Windows'ta kaydedilen .srt satırları \\r\\n ile biter. Çevrilmezse iki satırlı yazıların ortasında görünmez bir \\r kalır."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read(path: Path) -> pysubs2.SSAFile:
    data = path.read_bytes()
    encodings = ["utf-8-sig", "cp932", "cp1254"]
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ["utf-16"]
    for enc in encodings:
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        try:
            return pysubs2.SSAFile.from_string(unix_lines(text))
        except Exception as exc:  # pysubs2 biçime göre farklı hatalar verir
            raise ValueError("Bu dosya geçerli bir altyazı değil.") from exc
    raise ValueError("Dosyanın karakter kodlaması okunamadı.")


def _is_speech(event: pysubs2.SSAEvent) -> bool:
    return not (event.is_comment or event.is_drawing) and bool(event.plaintext.strip())


def document_from(ssa: pysubs2.SSAFile) -> Document:
    return Document([Cue(ev.start, ev.end, ev.plaintext.strip(), event=i)
                     for i, ev in enumerate(ssa.events) if _is_speech(ev)], ssa)


def load(path: str | Path) -> Document:
    return document_from(_read(Path(path)))


def dialog(text: str) -> list[str]:
    """İki kişinin alt alta yazılmış sözleri, tireleri olmadan. Tek kişiyse tek elemanlı liste."""
    parts = [line.strip() for line in text.split("\n") if line.strip()]
    if len(parts) > 1 and all(re.match(r"[-–—]", p) for p in parts):
        return [p.lstrip("-–— ") for p in parts]
    return [text]


def song_lines(cue: Cue) -> tuple[str, str]:
    """Şarkı sözünün ekrandaki üst ve alt yazısı. Baştan sona İngilizce olan satır yalnızca üstte görünür."""
    top, bottom = cue.romaji or cue.source, cue.target.strip()
    return top, "" if only_english(cue.source) and bottom in ("", cue.source.strip()) else bottom


_ABOVE = "\u2063"  # görünmez işaret: bu yazı ekranın üstünde duracak


def _place_above(path: Path) -> None:
    """pysubs2 .srt ve .vtt yazarken konumu atıyor, işaretli satırlara sonradan eklenir."""
    text = path.read_text(encoding="utf-8")
    if _ABOVE in text:
        text = re.sub(rf"(-->[^\n]*)\n{_ABOVE}", r"\1 line:5%\n", text) if path.suffix.lower() == ".vtt" else \
            text.replace(_ABOVE, "{\\an8}")
        path.write_text(text, encoding="utf-8", newline="\n")


def _song_events(cue: Cue, ext: str) -> list[pysubs2.SSAEvent]:
    out = []
    for text, name in zip(song_lines(cue), (SONG_TOP, SONG_BOTTOM)):
        if text:
            above = _ABOVE if name == SONG_TOP and ext != ".ass" else ""
            out.append(pysubs2.SSAEvent(cue.start, cue.end, above + text.replace("\n", r"\N"), style=name))
    return out


def save(doc: Document, path: str | Path, bilingual: bool = False, look: Look | None = None) -> int:
    """Dosyayı yazar, çevrilmediği için kaynak diliyle yazılan satır sayısını döner.

    look: .ass dosyasındaki font ve boyut. .srt ve .vtt görünüm bilgisi taşıyamaz.
    """
    ext = Path(path).suffix.lower()
    ssa = copy.deepcopy(doc.original) if doc.original else pysubs2.SSAFile()
    events = ssa.events
    kept = [ev for ev in events if not _is_speech(ev)]  # yorumlar ve çizimler aynen kalır
    missing = 0
    for cue in doc.cues:
        if cue.sign.strip():
            above = r"{\an8}" if ext == ".ass" else _ABOVE
            label = cue.sign.strip().replace("\r", "").replace("\n", r"\N")
            kept.append(pysubs2.SSAEvent(cue.start, cue.end, above + label, layer=1))
        text = cue.target.strip()
        if cue.song:
            missing += not text and not only_english(cue.source)
            kept += _song_events(cue, ext)
            continue
        if not text:
            missing += 1
            text = cue.source
        elif bilingual:
            text += "\n" + cue.source
        ev = copy.copy(events[cue.event]) if 0 <= cue.event < len(events) else pysubs2.SSAEvent()
        tags = _LEADING_TAGS.match(ev.text)
        ev.text = (tags.group(0) if tags else "") + text.replace("\r", "").replace("\n", r"\N")
        ev.start, ev.end = cue.start, cue.end
        kept.append(ev)
    ssa.events = sorted(kept, key=lambda ev: (ev.start, ev.end))
    if look and ext == ".ass":
        style.apply(ssa, look)
    ssa.save(str(path), encoding="utf-8")
    if ext != ".ass":
        _place_above(Path(path))
    return missing


# --- satır işlemleri ---

def merge(cues: list[Cue], first: int, last: int) -> None:
    """first..last arasındaki satırları tek satır yapar."""
    group = cues[first:last + 1]
    if len(group) < 2:
        return
    joiner = "" if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", group[0].source) else " "
    cues[first:last + 1] = [Cue(group[0].start, max(c.end for c in group),
                                joiner.join(" ".join(dialog(c.source)) for c in group),
                                " ".join(" ".join(dialog(c.target)) for c in group if c.target), group[0].event,
                                group[0].song, " ".join(c.romaji for c in group if c.romaji),
                                group[0].speaker if len({c.speaker for c in group}) == 1 else "",
                                group[0].tone if len({c.tone for c in group}) == 1 else "",
                                "\n".join(dict.fromkeys(c.sign for c in group if c.sign)))]


def _halve(text: str) -> tuple[str, str]:
    """Metni ortaya en yakın boşluk veya noktalamadan böler."""
    text = text.strip()
    if len(text) < 2:
        return text, ""
    cuts = [m.end() for m in re.finditer(r"[\s、。！？!?…,.]+", text) if 0 < m.end() < len(text)]
    cut = min(cuts, key=lambda c: abs(c - len(text) / 2), default=len(text) // 2)
    return text[:cut].strip(), text[cut:].strip()


def split(cues: list[Cue], i: int) -> None:
    """Satırı ikiye böler, süreyi metin uzunluğuna göre paylaştırır."""
    c = cues[i]
    (s1, s2), (t1, t2) = [tuple(p) if len(p := dialog(text)) == 2 else _halve(text) for text in (c.source, c.target)]
    if not s2 and not t2:
        return
    ratio = len(s1) / max(1, len(s1) + len(s2)) if s2 else 0.5
    mid = c.start + int((c.end - c.start) * ratio)
    r1, r2 = _halve(c.romaji)
    cues[i:i + 1] = [Cue(c.start, mid, s1, t1, c.event, c.song, r1, c.speaker, c.tone, c.sign),
                         Cue(mid, c.end, s2, t2, c.event, c.song, r2, c.speaker, c.tone, c.sign)]


def shift(cues: list[Cue], ms: int) -> None:
    for c in cues:
        length = c.end - c.start
        c.start = max(0, c.start + ms)
        c.end = c.start + length


def format_time(ms: int) -> str:
    s, ms = divmod(max(0, ms), 1000)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}.{ms // 100}"
