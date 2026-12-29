"""Zaman çizelgesinde seçili satırın kenarlarını sürükle veya dalgaya tıkla."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..studio import STEP_MS
from ..subs import format_time


class Timeline(QWidget):
    edited = Signal(int, int)
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(82)
        self.setMouseTracking(True)
        self.setToolTip("Konuma gitmek için tıkla. Mor aralığın kenarlarını sürükleyerek süreyi ayarla.")
        self.start, self.end = 0, 0
        self.left, self.right, self.cursor_ms = 0, 6000, 0
        self.peaks, self.edge = None, None
        self.lower, self.upper = 0, 0

    def select(self, cues, row, duration=0):
        self.edge = None
        if not 0 <= row < len(cues):
            self.start = self.end = 0
        else:
            c = cues[row]
            self.start, self.end = c.start, c.end
            self.lower = cues[row - 1].end if row else 0
            self.upper = cues[row + 1].start if row + 1 < len(cues) else (duration or c.end + 4000)
            pad = max(1000, (6000 - (c.end - c.start)) // 2)
            self.left = max(0, c.start - pad)
            self.right = max(c.end + pad, self.left + 6000)
        self.update()

    def follow(self, ms):
        self.cursor_ms = ms
        if self.isVisible():
            self.update()

    def x(self, ms):
        return (ms - self.left) / (self.right - self.left) * max(1, self.width() - 16) + 8

    def time_at(self, x):
        return round(self.left + (x - 8) / max(1, self.width() - 16) * (self.right - self.left))

    def hit(self, x):
        dist = min((abs(x - self.x(t)), name) for t, name in ((self.start, "start"), (self.end, "end")))
        return dist[1] if dist[0] <= 10 and self.end > self.start else None

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            x = e.position().x()
            self.edge = self.hit(x)
            if not self.edge:
                self.seek.emit(max(0, self.time_at(x)))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self.setCursor(Qt.SizeHorCursor if self.edge or self.hit(x) else Qt.PointingHandCursor)
        if not self.edge:
            return
        pos = self.time_at(x)
        if self.edge == "start" and self.end - 100 >= self.lower:
            self.start = max(self.left, self.lower, min(pos, self.end - 100))
        if self.edge == "end" and self.upper >= self.start + 100:
            self.end = min(self.right, self.upper, max(pos, self.start + 100))
        self.update()

    def mouseReleaseEvent(self, e):
        if self.edge:
            self.edge = None
            self.edited.emit(self.start, self.end)

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#151a28"))
            p.drawRoundedRect(QRectF(self.rect()), 7, 7)
            if self.start == self.end:
                p.setPen(QColor("#aeb9d4"))
                p.drawText(self.rect(), Qt.AlignCenter, "Zamanlamayı düzenlemek için bir satır seç")
                return
            x, y = self.x(self.start), self.x(self.end)
            p.fillRect(QRectF(x, 22, y - x, 51), QColor("#383358"))
            p.setPen(QColor("#acb9d9"))
            for pos in range(
                self.left // 1000, self.right // 1000 + 1, max(1, (self.right - self.left) // max(1, self.width() * 7))
            ):
                tx = self.x(pos * 1000)
                if 0 <= tx < self.width() - 40:
                    p.drawText(QPointF(tx, 15), f"{pos // 60:02d}:{pos % 60:02d}")
                    p.fillRect(QRectF(tx, 21, 1, 53), QColor("#3a4260"))
            if self.peaks is not None:
                visible = self.peaks[self.left // STEP_MS : self.right // STEP_MS]
                peak = max(0.02, float(visible.max())) if len(visible) else 1
                for xx in range(8, self.width() - 8, 3):
                    i = max(0, self.time_at(xx) // STEP_MS)
                    chunk = self.peaks[i : max(i + 1, self.time_at(xx + 3) // STEP_MS)]
                    amp = max(1, min(22, 21 * float(chunk.max()) / peak)) if len(chunk) else 1
                    p.fillRect(QRectF(xx, 48 - amp, 1.8, 2 * amp), QColor("#c0b4ff" if x < xx < y else "#7483ae"))
            else:
                p.drawText(
                    QRectF(0, 22, self.width(), 50), Qt.AlignCenter, "Ses dalgasını görmek için “Sesi yükle”ye bas"
                )
            for xx in (x, y):
                p.fillRect(QRectF(xx - 2, 21, 4, 53), QColor("#a78aff"))
            p.setPen(QPen(QColor("#62e4c4"), 2))
            pos = self.x(self.cursor_ms)
            p.drawLine(QPointF(pos, 21), QPointF(pos, 75))
            if self.edge:
                p.setPen(QColor("white"))
                p.fillRect(2, 0, 180, 21, QColor("#151a28"))
                p.drawText(8, 15, format_time(self.start) + "  -  " + format_time(self.end))
        finally:
            p.end()
