"""Altyazının görünümü: font, boyut, gölge. Ölçüler 1080p görüntüye göre pikseldir.

Varsayılan değerler kullanıcının beğendiği bir ekran görüntüsünden ölçüldü. Font (DINish) .ass dosyasının
içine gömülür, böylece oynatan bilgisayarda kurulu olması gerekmez.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pysubs2

FONT_DIR = Path(__file__).parent / "fontlar"
BUNDLED = {"DINish SemiBold": FONT_DIR / "DINish-SemiBold.ttf", "Altyazi Masal": FONT_DIR / "AltyaziMasal-Regular.ttf"}
INSTALLED = ("~/Library/Fonts", "/Library/Fonts", "%WINDIR%/Fonts", "%LOCALAPPDATA%/Microsoft/Windows/Fonts",
             "~/.local/share/fonts", "~/.fonts", "/usr/share/fonts", "/usr/local/share/fonts")
SIDE_MARGIN = 60
SONG_TOP, SONG_BOTTOM = "Sarki Ust", "Sarki Alt"  # dosyadaki stil adları
_PLACED = re.compile(r"\\(?:pos|move|an?\d|org|clip|p\d|k)", re.I)
_BLUR = re.compile(r"\\blur|\\be", re.I)


def _names(file: Path) -> dict[int, str]:
    """TTF veya OTF dosyasındaki adlar: 1 aile, 2 biçim, 4 tam ad, 16 geniş aile."""
    with file.open("rb") as f:
        head = f.read(12)
        if head[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
            return {}
        tables = f.read(16 * int.from_bytes(head[4:6], "big"))
        entry = next((tables[i:i + 16] for i in range(0, len(tables), 16) if tables[i:i + 4] == b"name"), None)
        if not entry:
            return {}
        f.seek(int.from_bytes(entry[8:12], "big"))
        data = f.read(int.from_bytes(entry[12:16], "big"))
    count, texts = int.from_bytes(data[2:4], "big"), int.from_bytes(data[4:6], "big")
    out: dict[int, str] = {}
    for i in range(6, 6 + 12 * count, 12):
        platform, _, _, kind, size, at = (int.from_bytes(data[i + n:i + n + 2], "big") for n in range(0, 12, 2))
        if kind in (1, 2, 4, 16) and (platform in (0, 3) or kind not in out):
            raw = data[texts + at:texts + at + size]
            out[kind] = raw.decode("utf-16-be" if platform in (0, 3) else "latin-1", "replace")
    return out


@lru_cache(maxsize=32)
def font_file(name: str) -> Path | None:
    """Fontun dosyası: programla gelen veya bilgisayara kurulmuş. Bulunursa altyazının içine gömülür."""
    if name in BUNDLED:
        return BUNDLED[name]
    best = None
    for folder in INSTALLED:
        for file in sorted(Path(os.path.expandvars(folder)).expanduser().rglob("*.[to]tf")):
            try:
                names = _names(file)
            except (OSError, ValueError):
                continue
            if name.casefold() in {names.get(k, "").casefold() for k in (1, 4, 16)}:
                if names.get(2, "").casefold() in ("regular", "normal", "book") or names.get(4, "").casefold() == name.casefold():
                    return file
                best = best or file
    return best


def _color(code: str) -> pysubs2.Color:
    value = int(code.lstrip("#"), 16)
    return pysubs2.Color(value >> 16, value >> 8 & 255, value & 255)


@dataclass
class SongLook:
    """Opening ve ending yazısı: üstte Latin harfli söz, altta çevirisi."""
    font: str = "Altyazi Masal"
    size: int = 94
    color: str = "#5c4bc9"
    edge: str = "#ffffff"
    outline: float = 3.9
    margin: int = 24  # üstten ve alttan
    fade: int = 200  # belirme ve kaybolma, milisaniye

    def styles(self, scale: float = 1.0) -> dict[str, pysubs2.SSAStyle]:
        side = round(SIDE_MARGIN * scale)
        common = dict(fontname=self.font, fontsize=round(self.size * scale, 1), outline=round(self.outline * scale, 2),
                      shadow=0, marginl=side, marginr=side, marginv=round(self.margin * scale),
                      primarycolor=_color(self.color), outlinecolor=_color(self.edge), backcolor=_color(self.edge))
        return {SONG_TOP: pysubs2.SSAStyle(alignment=pysubs2.Alignment.TOP_CENTER, **common),
                SONG_BOTTOM: pysubs2.SSAStyle(alignment=pysubs2.Alignment.BOTTOM_CENTER, **common)}


@dataclass
class Look:
    font: str = "DINish SemiBold"
    size: int = 66  # satır yüksekliği, ASS ölçüsü
    spacing: float = 2.5
    outline: float = 2.5
    blur: float = 4.0  # kenarın yumuşaklığı
    margin: int = 84  # alttan
    song: SongLook = field(default_factory=SongLook)

    def style(self, scale: float = 1.0) -> pysubs2.SSAStyle:
        side = round(SIDE_MARGIN * scale)
        return pysubs2.SSAStyle(
            fontname=self.font, fontsize=round(self.size * scale, 1), spacing=round(self.spacing * scale, 2),
            outline=round(self.outline * scale, 2), shadow=0, alignment=pysubs2.Alignment.BOTTOM_CENTER, marginl=side, marginr=side,
            marginv=round(self.margin * scale), primarycolor=pysubs2.Color(255, 255, 255),
            outlinecolor=pysubs2.Color(0, 0, 0), backcolor=pysubs2.Color(0, 0, 0))


def _uuencode(data: bytes) -> list[str]:
    """ASS'in [Fonts] bölümündeki kodlama: 3 bayt 4 karaktere, satır başına 80 karakter."""
    out = []
    for i in range(0, len(data), 3):
        part = data[i:i + 3]
        n = int.from_bytes(part.ljust(3, b"\0"), "big")
        out.append("".join(chr((n >> shift & 63) + 33) for shift in (18, 12, 6, 0))[:len(part) + 1])
    text = "".join(out)
    return [text[i:i + 80] for i in range(0, len(text), 80)]


def _main_style(ssa: pysubs2.SSAFile) -> str:
    """Konuşmaların stili: konumu elle verilmemiş satırlarda en çok kullanılan."""
    use: Counter[str] = Counter()
    for ev in ssa.events:
        if not (ev.is_comment or ev.is_drawing or ev.style in (SONG_TOP, SONG_BOTTOM) or _PLACED.search(ev.text)):
            use[ev.style] += len(ev.plaintext)
    return use.most_common(1)[0][0] if use else "Default"


def apply(ssa: pysubs2.SSAFile, look: Look) -> None:
    """Görünümü konuşma satırlarına uygular. Dosyada tabela ve şarkı stilleri varsa onlara dokunmaz."""
    own = "PlayResY" in ssa.info  # asıl dosya zaten stillendirilmiş bir .ass
    if own:
        name, scale = _main_style(ssa), float(ssa.info.get("PlayResY") or 1080) / 1080
    else:
        name, scale = "Default", 1.0
        ssa.info.update({"PlayResX": "1920", "PlayResY": "1080", "ScaledBorderAndShadow": "yes", "WrapStyle": "0",
                         "YCbCr Matrix": "TV.709"})
    ssa.styles[name] = look.style(scale)
    if look.blur:
        for ev in ssa.events:
            if ev.style == name and not ev.is_comment and not (own and _PLACED.search(ev.text)) \
                    and not _BLUR.search(ev.text):
                ev.text = f"{{\\blur{look.blur * scale:g}}}{ev.text}"
    fonts = [look.font]
    if any(ev.style in (SONG_TOP, SONG_BOTTOM) for ev in ssa.events):
        ssa.styles.update(look.song.styles(scale))
        fonts.append(look.song.font)
        for ev in ssa.events:
            if look.song.fade and ev.style in (SONG_TOP, SONG_BOTTOM) and "\\fad" not in ev.text:
                fade = min(look.song.fade, ev.duration // 4)
                ev.text = f"{{\\fad({fade},{fade})}}{ev.text}"
    for file in {f for f in map(font_file, fonts) if f}:
        ssa.fonts_opaque[f"{file.stem}_0{file.suffix}"] = _uuencode(file.read_bytes())
