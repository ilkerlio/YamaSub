"""Ayarlar, bul/değiştir ve toplu işlem pencereleri."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .. import config, pipeline, subs
from ..forums import SITES
from ..glossary import Glossary
from ..llm import LLM, LLMError, QuotaError
from ..subs import Cancelled
from .worker import Worker


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ayarlar")
        self.setMinimumWidth(560)
        self.settings = settings
        tabs = QTabWidget()

        llm = QWidget()
        form = QFormLayout(llm)
        self.key = QLineEdit(config.get_secret("llm_key"), echoMode=QLineEdit.Password)
        self.model = QComboBox(editable=True)
        self.model.setCurrentText(settings.llm_model)
        self.spares = QLineEdit(settings.fallback_models)
        self.spares.setToolTip("Asıl model yoğunsa (503) veya kotası dolarsa sırayla denenir. Virgülle ayır, "
                               "istemiyorsan boş bırak.")
        self.batch = QSpinBox(minimum=10, maximum=400, singleStep=10)
        self.batch.setValue(settings.batch_lines)
        self.batch.setToolTip("Büyük sayı günlük istek hakkını korur. Kendi bilgisayarında çalışan küçük bir model "
                              "kullanıyorsan 30-40 yap.")
        self.url = QLineEdit(settings.llm_url)
        self.test = QPushButton("Bağlantıyı dene ve modelleri getir")
        self.test.clicked.connect(self._try_key)
        self.extra = QPlainTextEdit(settings.extra_prompt)
        self.extra.setPlaceholderText("İsteğe bağlı. Örnek: Onii-chan gibi akrabalık sözlerini de koru. "
                                      "Küfürleri yumuşatma.")
        self.extra.setMaximumHeight(80)
        self.spares.setCursorPosition(0)  # uzun listenin başı görünsün
        form.addRow("API key", self.key)
        form.addRow("Model", self.model)
        form.addRow("Yedek modeller", self.spares)
        form.addRow("İstek başına satır", self.batch)
        form.addRow("Adres", self.url)
        form.addRow("", self.test)
        self.honorifics = QCheckBox("Japonca saygı eklerini yaz (Nami-san, Zoro-kun)", checked=settings.honorifics)
        form.addRow("Çeviri", self.honorifics)
        form.addRow("Ek istek", self.extra)
        tabs.addTab(llm, "LLM")

        speech = QWidget()
        form = QFormLayout(speech)
        self.whisper = QComboBox(editable=True)
        self.whisper.addItems(["large-v3-turbo", "large-v3", "medium", "small", "base", "tiny"])
        self.whisper.setCurrentText(settings.whisper_model)
        self.lang = QComboBox()
        for label, code in (("Japonca", "ja"), ("Korece", "ko"), ("Çince", "zh"), ("İngilizce", "en"),
                            ("Otomatik", "")):
            self.lang.addItem(label, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(settings.audio_language)))
        self.hints = QCheckBox("Karakter adlarını ses tanımaya ipucu olarak ver (deneysel)",
                               checked=settings.name_hints)
        self.embedded = QCheckBox("Toplu işlemde videodaki hazır altyazıyı ses tanımaya tercih et",
                                  checked=settings.prefer_embedded)
        self.bilingual = QCheckBox("Dışa aktarırken özgün satırı da ekle", checked=settings.bilingual)
        form.addRow("Model", self.whisper)
        form.addRow("Videonun dili", self.lang)
        note = QLabel("large-v3-turbo önerilir. Yavaş gelirse small seç. base ve tiny Japoncada belirgin hata yapar.")
        note.setWordWrap(True)
        form.addRow("", note)
        form.addRow(self.hints)
        form.addRow(self.embedded)
        form.addRow(self.bilingual)
        tabs.addTab(speech, "Ses ve dosya")

        data = QWidget()
        form = QFormLayout(data)
        self.use_forums = QCheckBox("Türkçe forumları oku (" + ", ".join(s.name for s in SITES) + ")",
                                    checked=settings.use_forums)
        self.use_anilist = QCheckBox("AniList'i kullan (karakter adları, İngilizce forum)",
                                     checked=settings.use_anilist)
        self.use_x = QCheckBox("X (Twitter) araması yap, ücretli", checked=settings.use_x)
        self.token = QLineEdit(config.get_secret("x_token"), echoMode=QLineEdit.Password)
        self.budget = QDoubleSpinBox(minimum=0, maximum=100, singleStep=0.25, prefix="$")
        self.budget.setValue(settings.x_budget_usd)
        self.max_terms = QSpinBox(minimum=1, maximum=50)
        self.max_terms.setValue(settings.max_terms)
        self.min_mentions = QSpinBox(minimum=1, maximum=100)
        self.min_mentions.setValue(settings.min_mentions)
        form.addRow(self.use_forums)
        form.addRow(self.use_anilist)
        form.addRow(self.use_x)
        form.addRow("X bearer token", self.token)
        form.addRow("X, bölüm başına en fazla", self.budget)
        form.addRow("En fazla yeni terim", self.max_terms)
        form.addRow("Karar için en az Türkçe kullanım", self.min_mentions)
        tabs.addTab(data, "Topluluk verisi")

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("Kaydet")
        box.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        box.accepted.connect(self.store)
        box.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(box)

    def _try_key(self):
        try:
            models = LLM(self.url.text().strip(), "", self.key.text().strip()).models()
        except (LLMError, ValueError) as exc:
            QMessageBox.warning(self, "Bağlantı", str(exc))
            return
        current = self.model.currentText()
        self.model.clear()
        self.model.addItems(models)
        self.model.setCurrentText(current)
        names = [current, *config.Settings(fallback_models=self.spares.text()).fallbacks()]
        missing = [m for m in names if m not in models]
        found = f"\nListede olmayan: {', '.join(missing)}. Listeden bir model seç." if missing else ""
        QMessageBox.information(self, "Bağlantı", f"Anahtar çalışıyor, {len(models)} model bulundu.{found}")

    def store(self):
        s = self.settings
        s.llm_model, s.llm_url = self.model.currentText().strip(), self.url.text().strip()
        s.batch_lines = self.batch.value()
        s.fallback_models, s.honorifics = self.spares.text().strip(), self.honorifics.isChecked()
        s.extra_prompt = self.extra.toPlainText().strip()
        s.whisper_model, s.audio_language = self.whisper.currentText().strip(), self.lang.currentData()
        s.name_hints = self.hints.isChecked()
        s.prefer_embedded, s.bilingual = self.embedded.isChecked(), self.bilingual.isChecked()
        s.use_x, s.use_anilist = self.use_x.isChecked(), self.use_anilist.isChecked()
        s.use_forums = self.use_forums.isChecked()
        s.x_budget_usd = self.budget.value()
        s.max_terms, s.min_mentions = self.max_terms.value(), self.min_mentions.value()
        config.save(s)
        stored = [config.set_secret("llm_key", self.key.text()), config.set_secret("x_token", self.token.text())]
        if not all(stored):
            QMessageBox.information(self, "Ayarlar", "Sistem kasası bulunamadı. Anahtarlar yalnızca "
                                                     "program açıkken hatırlanacak.")
        self.accept()


class ReplaceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Bul ve değiştir")
        self.find, self.to = QLineEdit(), QLineEdit()
        self.case = QCheckBox("Büyük/küçük harfe duyarlı")
        form = QFormLayout(self)
        form.addRow("Türkçe satırlarda bul", self.find)
        form.addRow("Şununla değiştir", self.to)
        form.addRow(self.case)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Tümünü değiştir")
        box.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        form.addRow(box)


class BatchDialog(QDialog):
    """Aynı serinin birden çok bölümünü sırayla işler."""

    def __init__(self, title: str, settings: config.Settings, make_llm, glossary: Glossary, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Toplu işlem")
        self.resize(720, 420)
        self.settings, self.make_llm, self.glossary = settings, make_llm, glossary
        self.worker: Worker | None = None
        self.files: list[Path] = []
        self.title = QLineEdit(title, placeholderText="Anime adı (hepsi aynı seri olmalı)")
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Dosya", "Durum"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for i in (0, 1):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
        self.b_add = QPushButton("Bölüm ekle")
        self.b_clear = QPushButton("Listeyi temizle")
        self.b_start = QPushButton("Başlat")
        self.b_add.clicked.connect(self.add)
        self.b_clear.clicked.connect(lambda: self.set_files([]))
        self.b_start.clicked.connect(self.start_or_stop)
        self.bar = QProgressBar()
        note = QLabel("Türkçe altyazı her bölümün yanına ad.tr.srt olarak yazılır. İlk bölümde seçilen terimler "
                      "sonrakilerde de kullanılır; en iyi sonuç için önce bir bölümün terimlerini ana pencerede "
                      "kontrol et.")
        note.setWordWrap(True)
        row = QHBoxLayout()
        for b in (self.b_add, self.b_clear):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.b_start)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.bar)
        layout.addLayout(row)
        self.set_files([])

    def add(self):
        exts = " ".join("*" + e for e in sorted(subs.SUB_EXTS | subs.MEDIA_EXTS))
        names, _ = QFileDialog.getOpenFileNames(self, "Bölümleri seç", "", f"Desteklenenler ({exts})")
        self.set_files(self.files + [p for p in map(Path, names) if p not in self.files])

    def set_files(self, files: list[Path]):
        self.files = files
        self.table.setRowCount(len(files))
        for i, p in enumerate(files):
            self.table.setItem(i, 0, QTableWidgetItem(p.name))
            self.table.setItem(i, 1, QTableWidgetItem("Bekliyor"))
        self.b_start.setEnabled(bool(files))

    def _status(self, item):
        row, text = item
        self.table.item(row, 1).setText(text)
        self.table.item(row, 1).setToolTip(text)

    def start_or_stop(self):
        if self.worker:
            self.worker.requestInterruption()
            self.b_start.setEnabled(False)
            return
        llm = self.make_llm()
        if not llm:
            return
        token = config.get_secret("x_token")
        cost = pipeline.x_estimate(self.settings, token) * len(self.files)
        if cost and QMessageBox.question(
                self, "X araması ücretli", f"{len(self.files)} bölüm için X hesabından en fazla yaklaşık "
                                           f"${cost:.2f} harcanabilir. Devam edilsin mi?") != QMessageBox.Yes:
            return
        files, title, settings, glossary = list(self.files), self.title.text().strip(), self.settings, self.glossary

        def job(progress, cancelled, partial):
            llm.cancelled = cancelled
            ok = 0
            for i, path in enumerate(files):
                if any(path.with_name(f"{path.stem}.tr{e}").exists() for e in subs.SUB_EXTS):
                    partial((i, "Atlandı: Türkçe altyazısı zaten var"))
                    continue

                def step(p, m, i=i):
                    partial((i, f"%{p} {m}"))
                    progress((i * 100 + p) // len(files), m)

                llm.restart()
                llm.on_wait = lambda text, i=i: partial((i, text))
                try:
                    out, doc, ev = pipeline.process_file(path, title, settings, llm, token, glossary, step, cancelled)
                except Cancelled:
                    partial((i, "Durduruldu"))
                    raise
                except QuotaError as exc:  # sonraki bölümler de aynı duvara çarpar
                    partial((i, "Yarıda kaldı, Başlat'a basınca kaldığı yerden sürer"))
                    return ok, str(exc)
                except Exception as exc:  # bir bölümün hatası diğerlerini durdurmasın
                    partial((i, f"Olmadı: {exc}"))
                    continue
                ok += 1
                partial((i, f"Bitti: {out.name} ({len(doc.cues)} satır, {len(ev.terms)} terim). {llm.warning}".strip()))
            progress(100, "")
            return ok, ""

        def finish(result):
            ok, quota = result
            self._end(f"{ok}/{len(files)} bölüm bitti.")
            if quota:
                QMessageBox.warning(self, "İstek hakkı doldu", f"{quota}\n\nBiten bölümler hazır. Yarıda kalan bölüm "
                                                               "Başlat'a yeniden basınca kaldığı yerden sürer.")

        self.worker = Worker(job, self)
        self.worker.progress.connect(lambda p, m: self.bar.setValue(p))
        self.worker.partial.connect(self._status)
        self.worker.done.connect(finish)
        self.worker.failed.connect(lambda t: self._end(t or "Durduruldu."))
        for w in (self.b_add, self.b_clear, self.title):
            w.setEnabled(False)
        self.b_start.setText("Durdur")
        self.worker.start()

    def _end(self, text: str):
        self.worker.wait()
        self.worker = None
        for w in (self.b_add, self.b_clear, self.title, self.b_start):
            w.setEnabled(True)
        self.b_start.setText("Başlat")
        self.setWindowTitle(f"Toplu işlem: {text}")

    def reject(self):
        if self.worker:
            self.worker.requestInterruption()
            self.setWindowTitle("Toplu işlem: durduruluyor…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker:
            self.worker.requestInterruption()
            event.ignore()
            return
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if event.key() not in (Qt.Key_Return, Qt.Key_Enter):  # Enter yanlışlıkla işi başlatmasın
            super().keyPressEvent(event)
