"""Altyazının görünümü: font, boyut, gölge. Ölçüler 1080p görüntüye göre pikseldir.

Varsayılan değerler kullanıcının beğendiği bir ekran görüntüsünden ölçüldü. Font (DINish) .ass dosyasının
içine gömülür, böylece oynatan bilgisayarda kurulu olması gerekmez.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pysubs2

FONT_DIR = Path(__file__).parent / "fontlar"
BUNDLED = {"DINish SemiBold": FONT_DIR / "DINish-SemiBold.ttf"}
SIDE_MARGIN = 60
_PLACED = re.compile(r"\\(?:pos|move|an?\d|org|clip|p\d|k)", re.I)
_BLUR = re.compile(r"\\blur|\\be", re.I)


@dataclass
class Look:
    font: str = "DINish SemiBold"
    size: int = 66  # satır yüksekliği, ASS ölçüsü
    spacing: float = 2.5
    outline: float = 2.5
    blur: float = 4.0  # kenarın yumuşaklığı
    margin: int = 84  # alttan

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
        if not (ev.is_comment or ev.is_drawing or _PLACED.search(ev.text)):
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
    file = BUNDLED.get(look.font)
    if file:
        ssa.fonts_opaque[f"{file.stem}_0{file.suffix}"] = _uuencode(file.read_bytes())
