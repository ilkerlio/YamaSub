"""Altyazılı video önizlemesi."""

from __future__ import annotations

from bisect import bisect_right

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QIcon, QPainter, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..style import Look
from ..subs import Cue, format_time, song_lines
from . import ICONS, caption


class Cover(QWidget):
    """Video açılana kadar siyah kutunun yerinde duran kapak."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("Cover { background: #0c0a20 } QLabel { color: white; font-size: 22px; font-weight: 600 }")
        icon = QLabel(alignment=Qt.AlignCenter)
        icon.setPixmap(QIcon(str(ICONS / "yamasub.png")).pixmap(104, 104))
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addStretch()
        layout.addWidget(icon)
        layout.addWidget(QLabel("YamaSub", alignment=Qt.AlignCenter))
        layout.addStretch()


class Player(QWidget):
    moved = Signal(int)  # gösterilen satırın sırası, yoksa -1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cues: list[Cue] = []
        self.starts: list[int] = []
        self.loop_span = None
        self.row = -1
        self.pending = -1  # video yüklenince gidilecek yer
        self.path = ""  # açık video
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.scene = QGraphicsScene(self)
        self.scene.setBackgroundBrush(QBrush(Qt.black))
        self.video = QGraphicsVideoItem()
        self.scene.addItem(self.video)
        self.look = Look()
        self.caption = QGraphicsPixmapItem()
        self.caption.setZValue(1)
        self.scene.addItem(self.caption)
        self.video.nativeSizeChanged.connect(lambda _: self._show_caption())
        self.player.setVideoOutput(self.video)

        self.view = QGraphicsView(self.scene)
        self.view.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setMinimumHeight(180)
        self.view.setFrameShape(QGraphicsView.NoFrame)
        self.cover = Cover(self.view)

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
        self.loop_span = None
        self.player.stop()
        self.pending, self.path = -1, path
        self.b_play.setEnabled(bool(path))
        self.cover.setVisible(not path)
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

    def play_from(self, ms: int) -> None:
        self.seek(max(0, ms))
        if self.b_play.isEnabled():
            self.player.play()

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
        if self.loop_span and self.player.playbackState() == QMediaPlayer.PlayingState:
            start, end = self.loop_span
            if ms >= min(end, self.player.duration() or end) - 25 and ms > start+100:
                self.player.setPosition(start)
                return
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
        cue = self.cues[self.row] if 0 <= self.row < len(self.cues) else Cue(0, 0, "")
        text = [cue.target, cue.source, "\n".join(x for x in (cue.target, cue.source) if x)][self.mode.currentIndex()]
        size = self.view.viewport().size()
        w, h = max(1, size.width()), max(1, size.height())
        self.cover.resize(w, h)
        self.scene.setSceneRect(QRectF(0, 0, w, h))
        self.video.setSize(QRectF(0, 0, w, h).size())
        native = self.video.nativeSize()
        fit = min(w / native.width(), h / native.height()) if native.width() > 0 else 0
        vw, vh = (round(native.width() * fit), round(native.height() * fit)) if fit else (w, h)
        ratio = self.devicePixelRatioF()
        size = round(vw * ratio), round(vh * ratio)
        image = caption.render_song(*song_lines(cue), self.look.song, *size) if cue.song \
            else caption.render(text, self.look, *size)
        if cue.sign and not cue.song:
            top = caption.render_song(cue.sign, "", self.look.song, *size)
            painter = QPainter(image)
            painter.drawImage(0,0,top)
            painter.end()
        image.setDevicePixelRatio(ratio)
        self.caption.setPixmap(QPixmap.fromImage(image))
        self.caption.setPos((w - vw) / 2, (h - vh) / 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_caption()

    def showEvent(self, event):
        super().showEvent(event)
        self._show_caption()
