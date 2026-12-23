"""Video oluşturma penceresi: altyazıyı göm veya ekle, istenirse AI ile 1080p'ye büyüt."""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from .. import config, upscale, video
from ..subs import Document
from .worker import Worker

TRIAL_SECONDS = 10
_MODES = ((video.BURN, "Görüntüye göm (her cihazda görünür)"),
          (video.TRACK, "Ayrı parça olarak ekle (.mkv, kapatılabilir)"), (video.NONE, "Altyazı ekleme"))
_NOTES = {"clean": "Sıkıştırma bozukluklarını siler, çizgileri keskinleştirir. 480p ve eski videolarda en iyisi, "
                   "ama yavaştır.",
          "faithful": "Çizimi değiştirmez, çok daha hızlıdır. Temiz 720p videolar için uygundur."}


class VideoDialog(QDialog):
    def __init__(self, source: Path, doc: Document, settings: config.Settings, position: float = 0.0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Video oluştur")
        self.setMinimumWidth(580)
        self.source, self.doc, self.settings, self.position = source, doc, settings, position
        self.worker: Worker | None = None
        self.info = video.inspect(str(source))
        self.target = video.full_hd(self.info)

        self.mode = QComboBox()
        for value, label in _MODES:
            self.mode.addItem(label, value)
        self.mode.setCurrentIndex(max(0, self.mode.findData(settings.video_mode)))
        self.upscale = QCheckBox("AI ile 1080p'ye büyüt")
        w, h = self.info.display
        self.size_note = QLabel(f"{w}x{h} → {self.target[0]}x{self.target[1]}" if self.target else
                                f"Video zaten {w}x{h}, büyütmeye gerek yok.")
        self.model = QComboBox()
        for key, kind in upscale.KINDS.items():
            self.model.addItem(kind.label, key)
        self.model.setCurrentIndex(max(0, self.model.findData(video.pick_model(self.info, settings.video_model))))
        self.model_note = QLabel(wordWrap=True)
        self.quality = QComboBox()
        for name in video.QUALITY:
            self.quality.addItem(name.capitalize(), name)
        self.quality.setCurrentIndex(max(0, self.quality.findData(settings.video_quality)))
        self.output = QLineEdit()
        choose = QPushButton("Seç…")
        choose.clicked.connect(self._choose)
        row = QHBoxLayout()
        row.addWidget(self.output, 1)
        row.addWidget(choose)
        form = QFormLayout()
        form.addRow("Altyazı", self.mode)
        form.addRow("Çözünürlük", self.upscale)
        form.addRow("", self.size_note)
        form.addRow("Model", self.model)
        form.addRow("", self.model_note)
        form.addRow("Kalite", self.quality)
        form.addRow("Çıktı", row)

        self.status = QLabel("Uzun işe başlamadan önce kısa bir deneme yap: kaliteyi ve toplam süreyi görürsün."
                             if self.target else "", wordWrap=True)
        self.bar = QProgressBar()
        self.b_trial = QPushButton(f"{TRIAL_SECONDS} saniyelik deneme")
        self.b_trial.clicked.connect(lambda: self.start(True))
        self.b_start = QPushButton("Başlat", default=True)
        self.b_start.clicked.connect(self._start_or_stop)
        buttons = QHBoxLayout()
        buttons.addWidget(self.b_trial)
        buttons.addStretch()
        buttons.addWidget(self.b_start)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status)
        layout.addWidget(self.bar)
        layout.addLayout(buttons)

        self.upscale.setChecked(bool(self.target) and settings.video_upscale)
        for signal in (self.mode.currentIndexChanged, self.model.currentIndexChanged, self.upscale.toggled):
            signal.connect(self._refresh)
        self._refresh()

    def _refresh(self, *_):
        busy = self.worker is not None
        big = self.upscale.isChecked()
        for w in (self.mode, self.output):
            w.setEnabled(not busy)
        self.upscale.setEnabled(bool(self.target) and not busy)
        self.model.setEnabled(big and not busy)
        self.model_note.setText(_NOTES[self.model.currentData()] if big else "")
        self.quality.setEnabled(not busy and (big or self.mode.currentData() == video.BURN))
        self.b_trial.setEnabled(not busy and self._possible())
        self.b_start.setEnabled(busy or self._possible())
        self.b_start.setText("Durdur" if busy else "Başlat")
        if not busy:
            self.output.setText(str(video.output_path(self.source, self.mode.currentData(), big)))

    def _possible(self) -> bool:
        return self.upscale.isChecked() or self.mode.currentData() != video.NONE

    def _choose(self):
        ext = Path(self.output.text()).suffix
        name, _ = QFileDialog.getSaveFileName(self, "Videoyu kaydet", self.output.text(), f"Video (*{ext})")
        if name:
            self.output.setText(name if name.lower().endswith(ext) else name + ext)

    def _start_or_stop(self):
        if self.worker:
            self.worker.requestInterruption()
            self.b_start.setEnabled(False)
            self.status.setText("Durduruluyor…")
        else:
            self.start(False)

    def start(self, trial: bool):
        output = Path(self.output.text().strip())
        if not trial and output.exists() and QMessageBox.question(
                self, "Dosya var", f"{output.name} zaten var. Üzerine yazılsın mı?") != QMessageBox.Yes:
            return
        s = self.settings
        s.video_mode, s.video_quality = self.mode.currentData(), self.quality.currentData()
        s.video_upscale = self.upscale.isChecked() if self.target else s.video_upscale
        s.video_model = self.model.currentData() if self.upscale.isChecked() else s.video_model
        config.save(s)
        begin = 0.0
        if trial:
            begin = max(0.0, min(self.position, self.info.seconds - TRIAL_SECONDS))
            output = Path(tempfile.gettempdir()) / f"altyazi-deneme{output.suffix}"
        job = video.Job(str(self.source), str(output), "", self.mode.currentData(),
                        self.model.currentData() if self.upscale.isChecked() else "", self.quality.currentData(),
                        s.audio_language, begin, float(TRIAL_SECONDS) if trial else 0.0)
        doc, look = copy.deepcopy(self.doc), s.look()

        def work(progress, cancelled, partial):
            return video.make(job, doc, look, progress, cancelled)

        self.worker = Worker(work, self)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(lambda r: self._done(r, trial))
        self.worker.failed.connect(self._failed)
        self.status.setText("Başlıyor…")
        self.bar.setValue(0)
        self._refresh()
        self.worker.start()

    def _progress(self, value: int, text: str):
        self.bar.setValue(value)
        self.status.setText(text)

    def _end(self):
        self.worker.wait()
        self.worker = None
        self._refresh()

    def _done(self, result: video.Result, trial: bool):
        self._end()
        self.bar.setValue(100)
        if trial:
            text = "Deneme hazır, video oynatıcında açıldı."
            if result.fps:
                total = self.info.seconds * float(self.info.rate) / result.fps
                text += (f" Hız {result.fps:.1f} kare/sn ({result.engine}). "
                         f"Bölümün tamamı yaklaşık {video.duration(total)} sürer.")
            self.status.setText(text)
        else:
            self.status.setText(f"Hazır: {Path(result.output).name} ({video.duration(result.seconds)} sürdü).")
        target = result.output if trial else str(Path(result.output).parent)
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def _failed(self, text: str):
        self._end()
        self.bar.setValue(0)
        self.status.setText("İşlem tamamlanamadı." if text else "Durduruldu.")
        if text:
            QMessageBox.warning(self, "Video oluşturulamadı", text)

    def reject(self):
        if self.worker:
            self._start_or_stop()
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker:
            self._start_or_stop()
            event.ignore()
            return
        super().closeEvent(event)


def open_dialog(parent, source: Path, doc: Document, settings: config.Settings, position: float) -> VideoDialog | None:
    """Pencereyi açar. Ana pencere bu sırada kullanılabilir."""
    try:
        dialog = VideoDialog(source, doc, settings, position, parent)
    except video.VideoError as exc:
        QMessageBox.warning(parent, "Video açılamadı", str(exc))
        return None
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.show()
    return dialog
