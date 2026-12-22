"""Altyazılı video önizlemesi."""

from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QComboBox, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QSlider,
    QVBoxLayout, QWidget,
)

from ..subs import Cue, format_time


class Player(QWidget):
    moved = Signal(int)  # gösterilen satırın sırası, yoksa -1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cues: list[Cue] = []
        self.starts: list[int] = []
        self.row = -1
        self.pending = -1  # video yüklenince gidilecek yer
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.scene = QGraphicsScene(self)
        self.scene.setBackgroundBrush(QBrush(Qt.black))
        self.video = QGraphicsVideoItem()
        self.scene.addItem(self.video)
        self.caption = QGraphicsPathItem()
        self.caption.setBrush(QBrush(Qt.white))
        self.caption.setPen(QPen(QColor("black"), 1))
        self.caption.setZValue(1)
        self.outline = QGraphicsPathItem()
        self.outline.setPen(QPen(QColor("black"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        self.scene.addItem(self.outline)
        self.scene.addItem(self.caption)
        self.player.setVideoOutput(self.video)

        self.view = QGraphicsView(self.scene)
        self.view.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setMinimumHeight(180)
        self.view.setFrameShape(QGraphicsView.NoFrame)

        self.b_play = QPushButton("Oynat")
        self.b_play.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.time = QLabel("0:00:00.0")
        self.mode = QComboBox()
        self.mode.addItems(["Türkçe", "Özgün", "İkisi"])
        self.mode.currentIndexChanged.connect(self._show_caption)
        self.tracks = QComboBox(visible=False, toolTip="Ses parçası")
        self.tracks.activated.connect(self.player.setActiveAudioTrack)
        bar = QHBoxLayout()
        bar.addWidget(self.b_play)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time)
        bar.addWidget(self.mode)
        bar.addWidget(self.tracks)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view, 1)
        layout.addLayout(bar)

        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(lambda ms: self.slider.setRange(0, ms))
        self.player.playbackStateChanged.connect(self._state)
        self.player.tracksChanged.connect(self._list_tracks)
        self.player.mediaStatusChanged.connect(self._loaded)
        self.player.errorOccurred.connect(lambda _, text: self.time.setText(f"Oynatılamadı: {text}"))
        self.b_play.setEnabled(False)

    def load(self, path: str) -> None:
        self.player.stop()
        self.pending = -1
        self.b_play.setEnabled(bool(path))
        self.player.setSource(QUrl.fromLocalFile(path) if path else QUrl())
        if path:
            self.player.pause()  # siyah ekran yerine ilk kareyi gösterir

    def set_cues(self, cues: list[Cue]) -> None:
        self.cues, self.starts = cues, [c.start for c in cues]
        self.row = -2
        self._position(self.player.position())

    def seek(self, ms: int) -> None:
        if not self.b_play.isEnabled():
            return
        if self.player.mediaStatus() in (QMediaPlayer.LoadingMedia, QMediaPlayer.NoMedia):
            self.pending = ms
        else:
            self.player.setPosition(ms)

    def _loaded(self, status) -> None:
        if self.pending >= 0 and status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia):
            ms, self.pending = self.pending, -1
            self.player.setPosition(ms)

    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self.b_play.isEnabled():
            self.player.play()

    def _state(self, state) -> None:
        self.b_play.setText("Duraklat" if state == QMediaPlayer.PlayingState else "Oynat")

    def _list_tracks(self) -> None:
        tracks = self.player.audioTracks()
        self.tracks.clear()
        for i, t in enumerate(tracks):
            self.tracks.addItem(t.stringValue(QMediaMetaData.Language) or f"Ses {i + 1}")
        self.tracks.setVisible(len(tracks) > 1)
        japanese = next((i for i in range(self.tracks.count()) if self.tracks.itemText(i).lower().startswith(
            ("ja", "jp"))), -1)
        if len(tracks) > 1 and japanese >= 0:
            self.tracks.setCurrentIndex(japanese)
            self.player.setActiveAudioTrack(japanese)

    def _position(self, ms: int) -> None:
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(format_time(ms))
        i = bisect_right(self.starts, ms) - 1
        row = i if i >= 0 and ms < self.cues[i].end else -1
        if row != self.row:
            self.row = row
            self._show_caption()
            self.moved.emit(row)

    def refresh(self) -> None:
        """Satır metni değiştiğinde ekrandaki yazıyı yeniler."""
        self._show_caption()

    def _show_caption(self) -> None:
        text = ""
        if 0 <= self.row < len(self.cues):
            c = self.cues[self.row]
            text = [c.target, c.source, "\n".join(x for x in (c.target, c.source) if x)][self.mode.currentIndex()]
        size = self.view.viewport().size()
        w, h = max(1, size.width()), max(1, size.height())
        self.scene.setSceneRect(QRectF(0, 0, w, h))
        self.video.setSize(QRectF(0, 0, w, h).size())
        font = QFont(self.font())
        font.setPixelSize(max(13, h // 14))
        font.setBold(True)
        path = QPainterPath()
        lines = text.split("\n") if text else []
        step = int(font.pixelSize() * 1.25)
        for n, line in enumerate(lines):
            part = QPainterPath()
            part.addText(0, 0, font, line)
            y = h - 14 - step * (len(lines) - 1 - n)
            path.addPath(part.translated((w - part.boundingRect().width()) / 2, y))
        self.caption.setPath(path)
        self.outline.setPath(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_caption()

    def showEvent(self, event):
        super().showEvent(event)
        self._show_caption()
