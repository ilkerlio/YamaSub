"""Altyazıyı önizlemede, dosyadaki görünümüyle çizer."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from ..style import BUNDLED, SIDE_MARGIN, Look, SongLook


@lru_cache(maxsize=None)
def _family(name: str) -> str:
    """Programla gelen fontu yükler ve Qt'nin verdiği adı döner."""
    file = BUNDLED.get(name)
    if not file:
        return name
    families = QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(file)))
    return families[0] if families else name


@lru_cache(maxsize=8)
def _font(name: str, height: float, spacing: float) -> QFont:
    """ASS'te boyut satır yüksekliğidir (üst + alt çıkıntı), Qt'de harf kutusu. Oranı fonttan bulur."""
    font = QFont(_family(name))
    if "SemiBold" in name:
        font.setWeight(QFont.DemiBold)
    font.setHintingPreference(QFont.PreferNoHinting)
    font.setPixelSize(200)
    m = QFontMetricsF(font)
    font.setPixelSize(max(4, round(200 * height / (m.ascent() + m.descent()))))
    font.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return font


def _blur(alpha: np.ndarray, sigma: float) -> np.ndarray:
    """Üç kutu ortalamasıyla Gauss bulanıklığı."""
    r = max(1, round(sigma))
    a = alpha.astype(np.float32)
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(a, pad), axis=axis)
            hi, lo = [slice(None)] * 2, [slice(None)] * 2
            hi[axis], lo[axis] = slice(2 * r + 1, None), slice(None, -(2 * r + 1))
            a = (c[tuple(hi)] - c[tuple(lo)]) / (2 * r + 1)
    return a


def _wrap(text: str, metrics: QFontMetricsF, width: float) -> list[str]:
    lines = []
    for part in text.split("\n"):
        line = ""
        for word in part.split(" "):
            if line and metrics.horizontalAdvance(f"{line} {word}") > width:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}" if line else word
        lines.append(line)
    return lines


def _canvas(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    return image


def _draw(image: QImage, text: str, font: QFont, step: float, margin: float, top: bool, fill: str, edge: str,
          outline: float, blur: float, spacing: float = 0.0) -> None:
    """Yazıyı görüntünün üstüne veya altına ortalar. Bütün ölçüler pikseldir."""
    width, height, k = image.width(), image.height(), image.height() / 1080
    m, path = QFontMetricsF(font), QPainterPath()
    lines = _wrap(text, m, width - 2 * SIDE_MARGIN * k)
    for n, line in enumerate(lines):
        x = (width - m.horizontalAdvance(line) + spacing) / 2
        y = margin + m.ascent() + step * n if top else height - margin - m.descent() - step * (len(lines) - 1 - n)
        path.addText(QPointF(x, y), font, line)
    if outline:
        mask = QImage(width, height, QImage.Format_Alpha8)
        mask.fill(0)
        p = QPainter(mask)
        p.setRenderHint(QPainter.Antialiasing)
        p.strokePath(path, QPen(QColor(0, 0, 0), 2 * outline, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, QColor(0, 0, 0))
        p.end()
        alpha = np.frombuffer(mask.bits(), np.uint8).reshape(height, mask.bytesPerLine())
        if blur:
            alpha = np.clip(_blur(alpha, blur * 0.85), 0, 255).astype(np.uint8)
        alpha = np.ascontiguousarray(alpha)
        halo = _canvas(width, height)
        halo.fill(QColor(edge))
        p = QPainter(halo)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, QImage(alpha.data, width, height, alpha.shape[1], QImage.Format_Alpha8).copy())
        p.end()
        p = QPainter(image)
        p.drawImage(0, 0, halo)
        p.end()
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.fillPath(path, QColor(fill))
    p.end()


def render(text: str, look: Look, width: int, height: int) -> QImage:
    """width x height boyutundaki video için saydam zeminde altyazı."""
    image, k = _canvas(width, height), height / 1080
    if text.strip() and min(width, height) >= 40:
        _draw(image, text, _font(look.font, look.size * k, look.spacing * k), look.size * k, look.margin * k, False,
              "#ffffff", "#000000", look.outline * k, look.blur * k, look.spacing * k)
    return image


def render_song(top: str, bottom: str, look: SongLook, width: int, height: int) -> QImage:
    """Opening ve ending: söz üstte, çevirisi altta."""
    image, k = _canvas(width, height), height / 1080
    font = _font(look.font, look.size * k, 0.0)
    for text, above in ((top, True), (bottom, False)):
        if text.strip() and min(width, height) >= 40:
            _draw(image, text, font, look.size * k, look.margin * k, above, look.color, look.edge, look.outline * k, 0)
    return image
