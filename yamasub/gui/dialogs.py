"""Ayarlar, bul/değiştir ve toplu işlem pencereleri."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTime
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from .. import config, oldsubs, pipeline, subs, video
from ..forums import SITES
from ..glossary import Glossary
from ..llm import LLM, LLMError, QuotaError
from ..songs import NAMES
from ..sources import SourceError
from ..style import BUNDLED, Look, SongLook
from ..subs import Cancelled
from . import caption
from .worker import Worker


def _page(form: QFormLayout) -> QWidget:
    """Sekme sayfası. Boş yer satırların arasına dağılmasın, altta kalsın."""
    page = QWidget()
    box = QVBoxLayout(page)
    box.addLayout(form)
    box.addStretch()
    return page


def _spin(low, high, step=0.5) -> QDoubleSpinBox:
    return QDoubleSpinBox(minimum=low, maximum=high, singleStep=step, decimals=1)


class _ColorButton(QPushButton):
    """Seçili rengi gösteren, tıklanınca renk penceresini açan düğme."""

    def __init__(self, on_change):
        super().__init__()
        self.on_change = on_change
        self.clicked.connect(self._ask)

    def set_color(self, code: str):
        self.color = QColor(code).name()
        swatch = QPixmap(32, 16)
        swatch.fill(QColor(self.color))
        self.setIcon(QIcon(swatch))
        self.setText(self.color)

    def _ask(self):
        color = QColorDialog.getColor(QColor(self.color), self, "Renk seç")
        if color.isValid():
            self.set_color(color.name())
            self.on_change()


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ayarlar")
        self.setMinimumWidth(560)
        self.settings = settings
        tabs = QTabWidget()

        form = QFormLayout()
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
        note = QLabel("İkinci servis (isteğe bağlı): Google'ın bütün modelleri tıkanırsa kullanılır. OpenAI uyumlu "
                      "her servis olur, örneğin ücretsiz modelleri olan OpenRouter.", wordWrap=True)
        self.backup_url = QLineEdit(settings.backup_url, placeholderText="https://openrouter.ai/api/v1")
        self.backup_model = QLineEdit(settings.backup_model, placeholderText="google/gemma-4-31b-it:free")
        self.backup_key = QLineEdit(config.get_secret("backup_key"), echoMode=QLineEdit.Password)
        form.addRow(note)
        form.addRow("İkinci adres", self.backup_url)
        form.addRow("İkinci model", self.backup_model)
        form.addRow("İkinci API key", self.backup_key)
        tabs.addTab(_page(form), "LLM")
        form = QFormLayout()
        self.dark = QCheckBox("Koyu tema", checked=settings.dark_mode)
        self.visual = QLineEdit(settings.vision_model, placeholderText="Boşsa ana model kullanılır")
        self.input_cost = _spin(0, 100000, .01)
        self.output_cost = _spin(0, 100000, .01)
        for box, value in ((self.input_cost, settings.input_rate),(self.output_cost,settings.output_rate)):
            box.setDecimals(4)
            box.setValue(value)
        form.addRow("Arayüz",self.dark)
        form.addRow("Görsel model",self.visual)
        form.addRow(QLabel("Sahne ve görsel OCR işlemleri görüntü destekli bir model gerektirir. "
                           "Ana API adresi ve anahtarı kullanılır. Gönderimden önce onay alınır.",wordWrap=True))
        form.addRow("Giriş (USD / 1 milyon token)",self.input_cost)
        form.addRow("Çıkış (USD / 1 milyon token)",self.output_cost)
        form.addRow(QLabel("İsteğe bağlı tahmin. Oturumdaki tüm modeller için aynı tarife kullanılır. "
                           "İki değer de sıfırsa maliyet tahmini kapalıdır.",wordWrap=True))
        tabs.addTab(_page(form), "Stüdyo")

        form = QFormLayout()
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
        tabs.addTab(_page(form), "Ses ve dosya")

        form = QFormLayout()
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
        self.use_old = QCheckBox("Eski Türkçe çevirilerdeki kullanımı da say", checked=settings.use_old_subs)
        self.anisub = QLineEdit(config.get_secret("anisub_token"), echoMode=QLineEdit.Password)
        self.b_anisub = QPushButton("Dene")
        self.b_anisub.clicked.connect(self._try_anisub)
        row = QHBoxLayout()
        row.addWidget(self.anisub, 1)
        row.addWidget(self.b_anisub)
        old_note = QLabel(f'AniSub hesabı ücretsiz. Token\'ı <a href="{oldsubs.TOKEN_PAGE}">Ayarlar &gt; API '
                          'Tokenları</a> sayfasından al. Elindeki dosyaları Terimler menüsünden de ekleyebilirsin.',
                          wordWrap=True, openExternalLinks=True)
        form.addRow(self.use_old)
        form.addRow("AniSub token", row)
        form.addRow("", old_note)
        form.addRow(self.use_forums)
        form.addRow(self.use_anilist)
        form.addRow(self.use_x)
        form.addRow("X bearer token", self.token)
        form.addRow("X, bölüm başına en fazla", self.budget)
        form.addRow("En fazla yeni terim", self.max_terms)
        form.addRow("Karar için en az Türkçe kullanım", self.min_mentions)
        tabs.addTab(_page(form), "Topluluk verisi")
        tabs.addTab(self._look_tab(settings), "Görünüm")
        tabs.addTab(self._song_tab(settings), "Şarkılar")

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("Kaydet")
        box.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        box.accepted.connect(self.store)
        box.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(box)

    def _look_tab(self, settings: config.Settings) -> QWidget:
        form = QFormLayout()
        self.font_name = QComboBox(editable=True)
        self.font_name.addItems([*BUNDLED, *QFontDatabase.families()])

        self.font_size = QSpinBox(minimum=20, maximum=160)
        self.spacing, self.outline, self.blur = _spin(0, 20), _spin(0, 12), _spin(0, 20)
        self.margin = QSpinBox(minimum=0, maximum=500, singleStep=4)
        self.format = QComboBox()
        self.format.addItem(".ass (font ve boyut dosyada saklanır)", "ass")
        self.format.addItem(".srt (görünümü oynatıcı belirler)", "srt")
        self.format.setCurrentIndex(max(0, self.format.findData(settings.subtitle_format)))
        reset = QPushButton("Varsayılana dön")
        reset.clicked.connect(lambda: self._set_look(Look()))
        self.sample = QLabel(alignment=Qt.AlignCenter)
        note = QLabel("Ölçüler 1080p görüntüye göredir, başka çözünürlükte aynı oranda küçülür.", wordWrap=True)
        for label, widget in (("Font", self.font_name), ("Boyut", self.font_size), ("Harf aralığı", self.spacing),
                              ("Kenar kalınlığı", self.outline), ("Kenar yumuşaklığı", self.blur),
                              ("Alttan boşluk", self.margin), ("Dosya biçimi", self.format), ("", reset)):
            form.addRow(label, widget)
        form.addRow(note)
        form.addRow(self.sample)
        self._set_look(settings.look())
        self.font_name.currentTextChanged.connect(self._draw_sample)
        for w in (self.font_size, self.spacing, self.outline, self.blur, self.margin):
            w.valueChanged.connect(self._draw_sample)
        return _page(form)

    def _look(self) -> Look:
        return Look(self.font_name.currentText().strip() or Look.font, self.font_size.value(), self.spacing.value(),
                    self.outline.value(), self.blur.value(), self.margin.value())

    def _set_look(self, look: Look):
        self.font_name.setCurrentText(look.font)
        for w, value in ((self.font_size, look.size), (self.spacing, look.spacing), (self.outline, look.outline),
                         (self.blur, look.blur), (self.margin, look.margin)):
            w.setValue(value)
        self._draw_sample()

    def _song_tab(self, settings: config.Settings) -> QWidget:
        form = QFormLayout()
        self.songs = QCheckBox("Opening ve ending'i bul: üstte Latin harfli sözü, altta Türkçesini yaz",
                               checked=settings.songs)
        self.song_font = QComboBox(editable=True)
        self.song_font.addItems([*BUNDLED, *QFontDatabase.families()])
        self.song_size = QSpinBox(minimum=20, maximum=200)
        self.song_color, self.song_edge = _ColorButton(self._draw_song), _ColorButton(self._draw_song)
        self.song_outline = _spin(0, 12)
        self.song_margin = QSpinBox(minimum=0, maximum=400, singleStep=4)
        reset = QPushButton("Varsayılana dön")
        reset.clicked.connect(lambda: self._set_song_look(SongLook()))
        self.song_sample = QLabel(alignment=Qt.AlignCenter)
        form.addRow(self.songs)
        for label, widget in (("Font", self.song_font), ("Boyut", self.song_size), ("Yazı rengi", self.song_color),
                              ("Kenar rengi", self.song_edge), ("Kenar kalınlığı", self.song_outline),
                              ("Üstten ve alttan boşluk", self.song_margin), ("", reset)):
            form.addRow(label, widget)
        form.addRow(QLabel("Şarkının yeri, videodaki bölüm işaretlerinden, AniSkip'ten veya önceki bölümle aynı olan "
                           "sesten bulunur. Bulunamazsa satırlarını seçip Satır menüsünden işaretle.", wordWrap=True))
        form.addRow(self.song_sample)
        self._set_song_look(settings.look().song)
        self.song_font.currentTextChanged.connect(self._draw_song)
        for w in (self.song_size, self.song_outline, self.song_margin):
            w.valueChanged.connect(self._draw_song)
        return _page(form)

    def _song_look(self) -> SongLook:
        return SongLook(self.song_font.currentText().strip() or SongLook.font, self.song_size.value(),
                        self.song_color.color, self.song_edge.color, self.song_outline.value(), self.song_margin.value())

    def _set_song_look(self, look: SongLook):
        self.song_color.set_color(look.color)
        self.song_edge.set_color(look.edge)
        self.song_font.setCurrentText(look.font)
        for w, value in ((self.song_size, look.size), (self.song_outline, look.outline), (self.song_margin, look.margin)):
            w.setValue(value)
        self._draw_song()

    def _draw_song(self, *_):
        self._show_sample(self.song_sample, lambda w, h: caption.render_song(
            "Kore wa mihon no moji desu", "Bu yalnızca örnek bir yazı", self._song_look(), w, h))

    def _draw_sample(self, *_):
        self._show_sample(self.sample, lambda w, h: caption.render(
            "Bugün rüzgâr arkadan esiyor.\nTam gökkuşağında gitme havası.", self._look(), w, h))

    def _show_sample(self, label: QLabel, draw):
        """Açık ve koyu zeminde gerçek oranıyla örnek."""
        w, h, ratio = 496, 279, self.devicePixelRatioF()
        image = QPixmap(round(w * ratio), round(h * ratio))
        shade = QLinearGradient(0, 0, image.width(), image.height())
        for at, color in ((0, "#22304f"), (0.45, "#7fa3c9"), (0.7, "#f3efe4"), (1, "#c98a5a")):
            shade.setColorAt(at, QColor(color))
        p = QPainter(image)
        p.fillRect(image.rect(), shade)
        p.drawImage(0, 0, draw(image.width(), image.height()))
        p.end()
        image.setDevicePixelRatio(ratio)
        label.setPixmap(image)

    def _try_anisub(self):
        token = self.anisub.text().strip()
        try:
            name = oldsubs.check_token(token) if token else ""
        except (SourceError, OSError, ValueError) as exc:  # requests hataları OSError'dır
            QMessageBox.warning(self, "AniSub", str(exc) if isinstance(exc, SourceError) else "Bağlantı kurulamadı.")
            return
        QMessageBox.information(self, "AniSub", f"Token çalışıyor ({name})." if token else "Önce token gir.")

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
        s.dark_mode = self.dark.isChecked()
        s.vision_model = self.visual.text().strip()
        s.input_rate, s.output_rate = self.input_cost.value(), self.output_cost.value()
        s.fallback_models, s.honorifics = self.spares.text().strip(), self.honorifics.isChecked()
        s.extra_prompt = self.extra.toPlainText().strip()
        s.whisper_model, s.audio_language = self.whisper.currentText().strip(), self.lang.currentData()
        s.name_hints = self.hints.isChecked()
        s.prefer_embedded, s.bilingual = self.embedded.isChecked(), self.bilingual.isChecked()
        s.use_x, s.use_anilist = self.use_x.isChecked(), self.use_anilist.isChecked()
        s.use_forums, s.use_old_subs = self.use_forums.isChecked(), self.use_old.isChecked()
        s.backup_url, s.backup_model = self.backup_url.text().strip(), self.backup_model.text().strip()
        look = self._look()
        s.font, s.font_size, s.letter_spacing = look.font, look.size, look.spacing
        s.outline, s.blur, s.bottom_margin = look.outline, look.blur, look.margin
        song = self._song_look()
        s.songs, s.song_font, s.song_size = self.songs.isChecked(), song.font, song.size
        s.song_color, s.song_edge, s.song_outline, s.song_margin = song.color, song.edge, song.outline, song.margin
        s.subtitle_format = self.format.currentData()
        s.x_budget_usd = self.budget.value()
        s.max_terms, s.min_mentions = self.max_terms.value(), self.min_mentions.value()
        config.save(s)
        stored = [config.set_secret(name, field.text()) for name, field in (
            ("llm_key", self.key), ("x_token", self.token), ("backup_key", self.backup_key),
            ("anisub_token", self.anisub)) if field.text().strip() or config.get_secret(name)]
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


class SongDialog(QDialog):
    """Bir aralığı opening veya ending olarak işaretler. Sözler ses tanımadan ya da kullanıcının yapıştırdığından gelir."""

    def __init__(self, kind: str, start: int, end: int, has_video: bool, known: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Opening veya ending")
        self.setMinimumWidth(480)
        self.kind = QComboBox()
        for code, name in NAMES.items():
            self.kind.addItem(name, code)
        self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))
        self.begin, self.finish = QTimeEdit(displayFormat="H:mm:ss"), QTimeEdit(displayFormat="H:mm:ss")
        self.begin.setTime(QTime(0, 0).addSecs(start // 1000))
        self.finish.setTime(QTime(0, 0).addSecs(-(-end // 1000)))
        self.listen = QCheckBox("Bu aralığı şarkı olarak yeniden dinle", checked=has_video and not known, enabled=has_video)
        self.lyrics = QPlainTextEdit()
        self.lyrics.setPlaceholderText("İsteğe bağlı: sözler elindeyse buraya yapıştır (Japonca veya Latin harfli, her dize "
                                       "ayrı satırda, yalnızca bölümde söylenen kısım). Duyulan sözlerin yerine geçer, "
                                       "zamanları program eşler.")
        form = QFormLayout(self)
        form.addRow("Tür", self.kind)
        form.addRow("Başlangıç", self.begin)
        form.addRow("Bitiş", self.finish)
        form.addRow(self.listen)
        form.addRow(self.lyrics)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Uygula")
        box.button(QDialogButtonBox.Cancel).setText("Vazgeç")
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        form.addRow(box)

    def span(self) -> tuple[int, int]:
        return self.begin.time().msecsSinceStartOfDay(), self.finish.time().msecsSinceStartOfDay()

    def _accept(self):
        start, end = self.span()
        if not 5000 <= end - start <= 600000:
            QMessageBox.warning(self, "Süre", "Bitiş, başlangıçtan en az 5 saniye, en fazla 10 dakika sonra olmalı.")
            return
        self.accept()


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
        self.make_video = QCheckBox("Bitince videoyu da oluştur (Video oluştur penceresindeki son ayarlarla)")
        note = QLabel("Türkçe altyazı her bölümün yanına yazılır. İlk bölümde seçilen terimler "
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
        layout.addWidget(self.make_video)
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
        token, anisub = config.get_secret("x_token"), config.get_secret("anisub_token")
        library, with_video = oldsubs.Library(config.old_subs_path()), self.make_video.isChecked()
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
                def step(p, m, i=i):
                    partial((i, f"%{p} {m}"))
                    progress((i * 100 + p) // len(files), m)

                llm.restart()
                llm.on_wait = lambda text, i=i: partial((i, text))
                try:
                    out = video.find_subtitle(path)
                    if out:
                        text = "" if with_video else "Atlandı: Türkçe altyazısı zaten var"
                    else:
                        out, doc, ev = pipeline.process_file(path, title, settings, llm, token, glossary, step,
                                                             cancelled, library=library, anisub_token=anisub)
                        text = (f"Bitti: {out.name} ({len(doc.cues)} satır, {len(ev.terms)} terim). "
                                f"{pipeline.notes(doc)} {llm.warning}")
                        ok += 1
                    if with_video:
                        text += " " + video.make_after(path, out, settings, step, cancelled)
                    partial((i, text.strip()))
                except Cancelled:
                    partial((i, "Durduruldu"))
                    raise
                except QuotaError as exc:  # sonraki bölümler de aynı duvara çarpar
                    partial((i, "Yarıda kaldı, Başlat'a basınca kaldığı yerden sürer"))
                    return ok, str(exc)
                except Exception as exc:  # bir bölümün hatası diğerlerini durdurmasın
                    partial((i, f"Olmadı: {exc}"))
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
        for w in (self.b_add, self.b_clear, self.title, self.make_video):
            w.setEnabled(False)
        self.b_start.setText("Durdur")
        self.worker.start()

    def _end(self, text: str):
        self.worker.wait()
        self.worker = None
        for w in (self.b_add, self.b_clear, self.title, self.make_video, self.b_start):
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
