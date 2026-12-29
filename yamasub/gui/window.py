"""Ana pencere."""

from __future__ import annotations

import copy
import re
import time
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import (
    HOME,
    __version__,
    asr,
    config,
    evaluate,
    glossary,
    honorifics,
    oldsubs,
    pipeline,
    project,
    quality,
    romaji,
    songs,
    sources,
    studio,
    subs,
)
from .. import media as media_file
from ..llm import LLM
from ..subs import Cue
from ..terms import MANUAL, MIXED, STRONG, WEAK, Term, consistency
from ..translate import repair, translate
from . import export, theme
from .desk import Desk
from .desk import button as action_button
from .dialogs import BatchDialog, ReplaceDialog, SettingsDialog, SongDialog
from .player import Player
from .worker import Worker

STATUS_COLOR = {STRONG: "#1f8a4c", MIXED: "#b7791f", WEAK: "#8a8f98", MANUAL: "#2f6fd6"}
BAD = QColor(214, 69, 65, 60)
WARN = QColor(214, 158, 46, 50)
SONG = QColor("#8f7ff0")  # şarkı satırlarının rengi, açık ve koyu temada okunur
UNDO_LIMIT = 50
SUB_FILTER = "Altyazı (*.srt *.ass *.vtt)"


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.setWordWrap(True)
    return t


def _cell(text: str, editable: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


class MainWindow(Desk, QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1320, 800)
        self.setAcceptDrops(True)
        self.settings = config.load()
        self.glossary = glossary.Glossary(config.glossary_path())
        self.library = oldsubs.Library(config.old_subs_path())
        self.doc = subs.Document()
        self.path: Path | None = None  # açılan video veya altyazı
        self.project_path: Path | None = None
        self.media: sources.Media | None = None
        self.media_title = ""
        self.terms: list[Term] = []
        self.imported: list[sources.Post] = []
        self.worker: Worker | None = None
        self.undo_stack: list[tuple] = []
        self.filling = False
        self.legacy = False
        self.dirty = False
        theme.apply(self.settings.dark_mode)
        self._build()
        self.player.look = self.settings.look()
        self._menus()
        self.autosave = QTimer(self, singleShot=True, interval=3000)
        self.autosave.timeout.connect(self._autosave)
        self.checker = QTimer(self, singleShot=True, interval=250)
        self.checker.timeout.connect(self._check)
        self.step = ""
        self.clock = QTimer(self, interval=1000)  # uzun adımlarda programın çalıştığı belli olsun
        self.clock.timeout.connect(self._tick)
        self._refresh()
        self.title.setFocus()

    # --- pencere kurulumu ---

    def _build(self):
        self.title = QLineEdit(placeholderText="Anime adı (romaji veya İngilizce)")
        self.title.setMinimumWidth(136)
        self.b_open = QPushButton("Aç")
        self.b_terms = QPushButton("Terimleri araştır")
        self.b_translate = QPushButton("Çevir")
        self.b_all = QPushButton("Hepsini yap")
        self.b_all.setObjectName("main")
        self.b_all.setToolTip("Terimleri araştırır, sonra çevirir")
        font = self.b_all.font()
        font.setBold(True)
        self.b_all.setFont(font)
        self.b_export = QPushButton("Altyazıyı kaydet")
        self.b_video = QPushButton("Video oluştur", toolTip="Altyazıyı videoya ekler, istenirse AI ile 1080p'ye büyütür")
        for button, slot in ((self.b_open, self.open_file), (self.b_terms, self.run_terms),
                             (self.b_translate, self.run_translate), (self.b_all, self.run_all),
                             (self.b_export, self.export), (self.b_video, self.make_video)):
            button.clicked.connect(lambda _=False, s=slot: s())
        top = QHBoxLayout()
        top.addWidget(QLabel("YamaSub", objectName="brand"))
        top.addSpacing(6)
        top.addWidget(self.b_open)
        top.addWidget(self.title, 1)
        for b in (self.b_all, self.b_terms, self.b_translate, self.b_export, self.b_video):
            top.addWidget(b)

        self.gear = action_button("Ayarlar", self.open_settings)
        top.addWidget(self.gear)
        self.search = QLineEdit(placeholderText="Satırlarda ara", clearButtonEnabled=True)
        self.search.textChanged.connect(self._filter)
        self.cue_table = _table(["Süre", "Özgün", "Türkçe", "Puan"])
        self.cue_table.setShowGrid(False)
        self.cue_table.horizontalHeaderItem(3).setToolTip("Kurallara dayalı kontrol puanı. Anlam doğruluğu olasılığı değildir.")
        self.cue_table.verticalHeader().setMinimumSectionSize(33)
        h = self.cue_table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Fixed)
        self.cue_table.setColumnWidth(3, 57)
        self.cue_table.itemChanged.connect(self._cue_edited)
        self.cue_table.itemSelectionChanged.connect(self._row_selected)
        self.cue_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.cue_table.customContextMenuRequested.connect(
            lambda pos: self.row_menu.exec(self.cue_table.viewport().mapToGlobal(pos)))
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        ll.addLayout(filters)
        ll.addWidget(self.cue_table, 1)

        self.term_table = _table(["Terim", "Seçilen karşılık", "Kanıt"])
        self.term_table.setShowGrid(False)
        self.term_table.verticalHeader().setDefaultSectionSize(35)
        h = self.term_table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.term_table.itemSelectionChanged.connect(self._show_term)
        self.b_add = QPushButton("Terim ekle")
        self.b_del = QPushButton("Sil")
        self.b_add.clicked.connect(self.add_term)
        self.b_del.clicked.connect(self.delete_term)
        tb = QHBoxLayout()
        tb.addWidget(self.b_add)
        tb.addWidget(self.b_del)
        self.detail = QTextBrowser(openExternalLinks=True)
        self.detail.setPlaceholderText("Bir terim seçince hangi karşılığın kaç kez kullanıldığı burada görünür.")
        terms = QWidget()
        tl = QVBoxLayout(terms)
        tl.addWidget(self.term_table, 3)
        tl.addLayout(tb)
        tl.addWidget(self.detail, 2)

        self.issues = QListWidget()
        self.issues.setToolTip("Uyarıya tıkla veya çift tıklayarak repliği döngüde oynat.")
        self.issues.itemClicked.connect(self._issue_clicked)
        self.issues.itemDoubleClicked.connect(self._issue_opened)
        self.fixable: list[int] = []  # LLM'in düzeltebileceği satırlar
        self.b_fix = QPushButton()
        self.b_fix.clicked.connect(lambda _=False: self.fix_issues())
        control = QWidget()
        cl = QVBoxLayout(control)
        cl.addWidget(self.issues, 1)
        cl.addWidget(self.b_fix)
        self.player = Player()
        self.player.moved.connect(self._follow)
        self.tabs = QTabWidget()
        self.tabs.addTab(terms, "Terimler")
        self.tabs.addTab(control, "Kontrol")
        self.setup_desk(ll)
        filters.addWidget(self.review_only)
        filters.addWidget(self.next_review)
        tl.insertWidget(0, self.source_count)
        right = QSplitter(Qt.Vertical)
        right.addWidget(self.player)
        right.addWidget(self.tabs)
        right.setSizes([330, 430])
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([780, 520])

        self.bar = QProgressBar(maximumWidth=220, visible=False)
        self.b_cancel = QPushButton("Durdur", visible=False)
        self.b_cancel.clicked.connect(self.cancel)
        self.message = QLabel("Bir video veya altyazı aç ya da dosyayı pencereye sürükle.")
        self.score = QLabel(objectName="metric")
        self.score.setToolTip("Tutarlılık, çeviride seçili karşılığın kullanımını ölçer. Kaynak desteği Terimler sekmesinde.")
        self.session_btn = action_button("Oturum", self.session_info)
        self.session_btn.setToolTip("İstek, token, maliyet ve kaynak kullanımı")
        self.message.setMinimumWidth(0)
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.message.setTextFormat(Qt.PlainText)

        self.statusBar().addWidget(self.message, 1)
        self.statusBar().addPermanentWidget(self.score)
        self.statusBar().addPermanentWidget(self.bar)
        self.statusBar().addPermanentWidget(self.b_cancel)
        self.statusBar().addPermanentWidget(self.session_btn)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(13,12,13,4)
        layout.setSpacing(10)
        layout.addLayout(top)
        layout.addWidget(split, 1)
        self.setCentralWidget(root)

    def _action(self, menu: QMenu, text: str, slot, keys=None) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(lambda _=False: slot())
        if keys:
            action.setShortcut(QKeySequence(keys))
        menu.addAction(action)
        return action

    def _menus(self):
        bar = self.menuBar()
        m = bar.addMenu("Dosya")
        self.a_open = self._action(m, "Aç…", self.open_file, QKeySequence.Open)
        self.a_save = self._action(m, "Projeyi kaydet", self.save_project, QKeySequence.Save)
        self.a_save_as = self._action(m, "Projeyi farklı kaydet…", lambda: self.save_project(True))
        self.a_export = self._action(m, "Altyazıyı kaydet…", self.export, "Ctrl+E")
        self.a_video = self._action(m, "Video oluştur (1080p, gömülü altyazı)…", self.make_video, "Ctrl+Shift+E")
        m.addSeparator()
        self.a_batch = self._action(m, "Toplu işlem…", self.open_batch, "Ctrl+B")

        self.row_menu = m = bar.addMenu("Satır")
        self.a_undo = self._action(m, "Geri al", self.undo, QKeySequence.Undo)
        m.addSeparator()
        self.row_actions = [
            self._action(m, "Seçili satırları yeniden çevir", self.retranslate, "F5"),
            self._action(m, "Seçili satırları birleştir", self.merge_rows, "Ctrl+J"),
            self._action(m, "Satırı böl", self.split_row, "Ctrl+K"),
            self._action(m, "Buraya satır ekle", self.insert_row, "Ctrl+I"),
            self._action(m, "Seçili satırları sil", self.delete_rows, "Ctrl+Backspace"),
        ]
        m.addSeparator()
        self.row_actions += [
            self._action(m, "Opening veya ending olarak işaretle…", self.mark_song, "Ctrl+Shift+M"),
            self._action(m, "Şarkı işaretini kaldır", self.unmark_song),
        ]
        m.addSeparator()
        self.a_shift = self._action(m, "Tüm zamanları kaydır…", self.shift_times)
        self.a_replace = self._action(m, "Bul ve değiştir…", self.replace_text, "Ctrl+Shift+F")
        self._action(m, "Oynat / duraklat", self.player.toggle, "Ctrl+P")

        m = bar.addMenu("Terimler")
        self.a_old = self._action(m, "Eski Türkçe çeviri ekle (.srt, .ass, .zip, .rar)…", self.import_old_subs)
        self.a_import = self._action(m, "Forum dosyası ekle (.txt, .csv)…", self.import_posts)
        self.a_terms_in = self._action(m, "Sözlük içe aktar (.csv)…", self.import_terms)
        self.a_terms_out = self._action(m, "Sözlük dışa aktar (.csv)…", self.export_terms)

        m = bar.addMenu("Araçlar")
        self._action(m, "İncelenecek sonraki satır", self.advance, "F8")
        self._action(m, "Sahne inceleme", lambda: self.tabs.setCurrentIndex(self.inspector), "F6")
        self.a_review = self._action(m,"Kontrol raporunu kaydet…",self.review_report)
        self._action(m, "Oturum ve maliyet", self.session_info)
        self.a_compare = self._action(m, "Değerlendirme raporu…", self.run_compare)
        self.a_settings = self._action(m, "Ayarlar…", self.open_settings, QKeySequence.Preferences)
        m.addSeparator()
        self._action(m, "YamaSub hakkında", self.about).setMenuRole(QAction.AboutRole)

    def _refresh(self):
        busy = self.worker is not None
        has = bool(self.doc.cues)
        for w in (self.b_open, self.a_open, self.a_settings, self.title, self.a_import, self.a_old, self.a_batch):
            w.setEnabled(not busy)
        for w in (self.b_terms, self.b_translate, self.b_all, self.b_export, self.b_add, self.a_save, self.a_save_as,
                  self.a_export, self.a_shift, self.a_replace, self.a_terms_in, *self.row_actions):
            w.setEnabled(has and not busy)
        self.a_review.setEnabled(has and not busy)
        self.a_undo.setEnabled(bool(self.undo_stack) and not busy)
        for w in (self.b_del, self.a_terms_out, self.a_compare):
            w.setEnabled(has and bool(self.terms) and not busy)
        for t in (self.cue_table, self.term_table):
            t.setEnabled(not busy)
        self._refresh_fix()
        self.gear.setEnabled(not busy)
        self.issues.setEnabled(not busy)
        self.player.tracks.setEnabled(not busy)
        self.desk_state()
        self.bar.setVisible(busy)
        self.b_cancel.setVisible(busy)
        name = self.project_path or self.path
        self.setWindowTitle(("• " if self.dirty else "") + (f"{name.name} - " if name else "") + "YamaSub")

    def _refresh_fix(self):
        n = len(self.fixable)
        self.b_fix.setText(f"Sorunlu {n} satırı LLM'e düzelttir" if n else "Düzeltilecek satır yok")
        self.b_fix.setEnabled(bool(n) and self.worker is None)

    def about(self):
        QMessageBox.about(self, "YamaSub", f"""<h3>YamaSub {__version__}</h3>
            <p>Anime bölümlerini Türkçe altyazıya çevirir. Adı, Japon efsanelerinde sesine yankıyla cevap veren
            dağ ruhu <i>yamabiko</i>'dan gelir.</p><p><a href="{HOME}">{HOME.removeprefix("https://")}</a></p>""")

    def _ask(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    # --- arka plan işleri ---

    def _start(self, job, on_done, on_partial=None):
        self.stop_loop()
        self.worker = Worker(job, self)
        self.worker.progress.connect(self._progress)
        if on_partial:
            self.worker.partial.connect(on_partial)
        self.worker.done.connect(lambda r: self._finish(on_done, r))
        self.worker.failed.connect(self._failed)
        self.bar.setValue(0)
        self.step, self.started = "Başlıyor…", time.monotonic()
        self._tick()
        self.clock.start()
        self._refresh()
        self.worker.start()

    def _tick(self):
        seconds = int(time.monotonic() - self.started)
        pct = self.bar.value()
        left = round(seconds*(100-pct)/pct) if 4 < pct < 99 and seconds >= 4 else 0
        eta = f"  •  Yaklaşık {left//60}:{left%60:02d} kaldı" if left else ""
        self.message.setText(f"{self.step}  [{seconds // 60}:{seconds % 60:02d}]{eta}")
        self.message.setToolTip(self.message.text())

    def _progress(self, value: int, text: str):
        if value >= 0:
            self.bar.setValue(value)
        self.step = text
        self._tick()

    def _finish(self, on_done, result):
        self.clock.stop()
        self.worker.wait()
        self.worker.job = None
        self.worker.deleteLater()
        self.worker = None
        self.record_usage()
        on_done(result)
        self._refresh()
        self.cue_table.setFocus()

    def _failed(self, text: str):
        self.clock.stop()
        self.worker.wait()
        self.worker.job = None
        self.worker.deleteLater()
        self.worker = None
        self.record_usage()
        self._show_all()
        done = sum(bool(c.target) for c in self.doc.cues)
        kept = f" {done} satır çevrilmiş durumda, Çevir'e basınca kalanlar tamamlanır." \
            if 0 < done < len(self.doc.cues) else ""
        self.message.setText(("İşlem tamamlanamadı." if text else "Durduruldu.") + kept)
        if text:
            QMessageBox.warning(self, "Olmadı", text + kept)

    def cancel(self):
        if self.worker:
            self.worker.requestInterruption()
            self._progress(-1, "Durduruluyor, sıradaki adım bitince…")

    def _llm(self) -> LLM | None:
        key = config.get_secret("llm_key")
        local = any(h in self.settings.llm_url for h in ("localhost", "127.0.0.1"))
        if not key and not local:
            QMessageBox.information(self, "API key gerekli", "Araçlar > Ayarlar'dan LLM API key'ini gir.")
            return None
        return LLM(self.settings.llm_url, self.settings.llm_model, key, **config.llm_options(self.settings))

    def _active_terms(self) -> list[Term]:
        return honorifics.active_terms(self.terms, self.settings.honorifics)

    def _honorifics(self) -> honorifics.Honorifics | None:
        return honorifics.build(self.settings.honorifics, self.media.names if self.media else (), self.terms)

    def _current_title(self) -> str:
        """Ad değiştiyse önceki animenin karakter bilgisi kullanılmasın."""
        title = self.title.text().strip()
        if title != self.media_title:
            self.media, self.media_title = None, title
        return title

    def _series(self) -> str:
        return glossary.series_key(self.media, self._current_title())

    # --- dosya açma ve kaydetme ---

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.worker:
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = Path(event.mimeData().urls()[0].toLocalFile())
        if path.is_file() and self._may_discard():
            self.load_path(path)

    def _may_discard(self) -> bool:
        return not self.dirty or self._ask("Kaydedilmemiş değişiklik", "Kaydetmediğin değişiklikler silinecek. "
                                                                       "Devam edilsin mi?")

    def open_file(self):
        if not self._may_discard():
            return
        exts = " ".join("*" + e for e in sorted(subs.SUB_EXTS | subs.MEDIA_EXTS | {project.EXT}))
        name, _ = QFileDialog.getOpenFileName(self, "Video, altyazı veya proje seç", "", f"Desteklenenler ({exts})")
        if name:
            self.load_path(Path(name))

    def load_path(self, path: Path):
        ext = path.suffix.lower()
        if ext == project.EXT:
            try:
                self._open_project(project.load(path), path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Proje açılamadı", str(exc))
            return
        if ext not in subs.SUB_EXTS | subs.MEDIA_EXTS:
            QMessageBox.warning(self, "Dosya açılamadı", f"{ext or 'Bu dosya türü'} desteklenmiyor.")
            return
        embedded = None
        if ext in subs.MEDIA_EXTS:
            try:
                found = media_file.text_subtitles(media_file.probe(str(path)))
            except Exception as exc:
                QMessageBox.warning(self, "Video açılamadı", str(exc))
                return
            if found:
                choices = ["Konuşmayı ses tanımayla yaz"] + [f"Videodaki altyazıyı kullan: {t.label}" for t in found]
                choice, ok = QInputDialog.getItem(self, "Kaynak", "Bu videoda hazır altyazı var. Hangisinden "
                                                  "çevrilsin?", choices, 0, False)
                if not ok:
                    return
                n = choices.index(choice)
                embedded = found[n - 1] if n else None
        title, settings, media = self._current_title(), copy.copy(self.settings), self.media
        settings.prefer_embedded = False  # seçim yukarıda yapıldı

        def job(progress, cancelled, partial):
            return pipeline.open_document(path, settings, title, media, progress, cancelled, embedded)

        def done(result):
            self.media = result[0]
            self._opened(path, result[1])

        self._start(job, done)

    def _opened(self, path: Path, doc: subs.Document):
        self.path, self.project_path, self.doc, self.terms = path, None, doc, []
        self.legacy = False
        self.reset_audio()
        self.review_rows.clear()
        self.review_only.blockSignals(True)
        self.review_only.setChecked(False)
        self.review_only.blockSignals(False)
        self.undo_stack.clear()
        self.cue_table.clearSelection()
        is_video = path.suffix.lower() in subs.MEDIA_EXTS
        video = path if is_video else next(
            (p for e in subs.MEDIA_EXTS if (p := path.with_suffix(e)).exists()), None)
        self.player.load(str(video) if video else "")
        self.dirty = is_video and bool(doc.cues)  # ses tanıma emeği kaybolmasın
        self._show_all()
        if self.dirty:
            self._autosave()
        self.message.setText(f"{path.name}: {len(doc.cues)} satır.{self._song_note(is_video)}" if doc.cues
                             else "Dosyada konuşma bulunamadı.")

    def _song_note(self, is_video: bool) -> str:
        kinds = [songs.NAMES[k] for k in dict.fromkeys(c.song for c in self.doc.cues if c.song)]
        if kinds:
            return f" Bulunan şarkı: {', '.join(kinds)}."
        long = bool(self.doc.cues) and self.doc.cues[-1].end > 10 * 60 * 1000
        return " Opening bulunamadı, varsa ilk satırını seçip Satır menüsünden işaretle." \
            if is_video and long and self.settings.songs else ""

    def _project(self) -> project.Project:
        return project.Project(self.doc, self.terms, self.title.text().strip(), self.media, str(self.path or ""))

    def _open_project(self, p: project.Project, path: Path | None):
        self.title.setText(p.title)
        self.media, self.media_title = p.media, p.title
        self._opened(Path(p.path or "proje.srt"), p.doc)
        self.terms, self.project_path, self.dirty = p.terms, path, path is None
        self.legacy = p.version < project.VERSION
        self._show_all()
        done = sum(bool(c.target) for c in self.doc.cues)
        old = " Ses eski sürümle dinlenmiş, yeni ses tanıma için videoyu yeniden aç." \
            if p.version < 2 and self.path.suffix.lower() in subs.MEDIA_EXTS else ""
        self.message.setText(f"Proje açıldı: {len(self.doc.cues)} satır, {done} çevrilmiş, {len(self.terms)} terim.{old}")

    def save_project(self, ask: bool = False):
        path = self.project_path
        if ask or not path or self.legacy:
            start = str(self.path.with_suffix(project.EXT)) if self.path else "proje" + project.EXT
            if self.legacy:
                start = str((path or Path(start)).with_suffix(".v16" + project.EXT))
            name, _ = QFileDialog.getSaveFileName(self, "Projeyi kaydet", start, f"Proje (*{project.EXT})")
            if not name:
                return
            path = Path(name if name.endswith(project.EXT) else name + project.EXT)
        try:
            project.save(self._project(), path)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", str(exc))
            return
        self.project_path, self.dirty, self.legacy = path, False, False
        pipeline.remember_songs(self.path, self.doc.cues)
        self._clear_autosave()
        self._refresh()
        self.message.setText(f"Proje kaydedildi: {path.name}")

    def export(self):
        known = self.path and self.path.suffix.lower() in subs.SUB_EXTS
        ext = self.path.suffix.lower() if known else f".{self.settings.subtitle_format}"
        start = str(self.path.with_name(f"{self.path.stem}.tr{ext}")) if self.path else f"altyazi.tr{ext}"
        name, _ = QFileDialog.getSaveFileName(self, "Altyazıyı kaydet", start, SUB_FILTER)
        if not name:
            return
        if Path(name).suffix.lower() not in subs.SUB_EXTS:
            name += ext
        try:
            missing = subs.save(self.doc, name, self.settings.bilingual, self.settings.look())
        except Exception as exc:
            QMessageBox.warning(self, "Kaydedilemedi", str(exc))
            return
        pipeline.remember_songs(self.path, self.doc.cues)
        note = f" {missing} satır çevrilmediği için özgün dilde kaldı." if missing else ""
        self.message.setText(f"Altyazı kaydedildi: {Path(name).name}.{note}")

    def make_video(self):
        source = self.player.path or self.path
        if not source or Path(source).suffix.lower() not in subs.MEDIA_EXTS:
            QMessageBox.information(self, "Video gerekli", "Önce bir video aç. Altyazı dosyası açtıysan video aynı "
                                                           "klasörde ve aynı adda olmalı.")
            return
        export.open_dialog(self, Path(source), self.doc, self.settings, self.player.player.position() / 1000)

    # --- otomatik kayıt ---

    def _changed(self):
        self.dirty = True
        self.autosave.start()
        self.checker.start()
        self._refresh()

    def _autosave(self):
        if self.doc.cues:
            try:
                project.save(self._project(), config.autosave_path())
            except OSError:
                pass  # otomatik kayıt çalışmayı kesmesin

    def _clear_autosave(self):
        self.autosave.stop()
        config.autosave_path().unlink(missing_ok=True)

    def offer_recovery(self):
        """Program beklenmedik kapandıysa son çalışmayı geri getirmeyi önerir."""
        path = config.autosave_path()
        if not path.exists():
            return
        try:
            saved = project.load(path)
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            return
        name = Path(saved.path).name or saved.title or "adsız"
        if self._ask("Kaydedilmemiş çalışma", f"Son çalışman kaydedilmeden kapanmış ({name}). Geri getirilsin mi?"):
            self._open_project(saved, None)
        else:
            path.unlink(missing_ok=True)

    # --- terimler ---

    def _confirm_cost(self) -> bool:
        cost = pipeline.x_estimate(self.settings, config.get_secret("x_token"))
        return not cost or self._ask("X araması ücretli", f"Bu arama X hesabından en fazla yaklaşık ${cost:.2f} "
                                                          "harcayabilir. Devam edilsin mi?")

    def _wire(self, llm: LLM, cancelled, progress) -> None:
        llm.cancelled = cancelled
        llm.on_wait = lambda text: progress(-1, text)

    def run_terms(self):
        self._run(True, False)

    def run_translate(self):
        self._run(False, True)

    def run_all(self):
        # Yarım kalmış çeviriye devam ediliyorsa terimleri yeniden araştırıp istek hakkı harcama
        done = sum(bool(c.target) for c in self.doc.cues)
        self._run(not (self.terms and 0 < done < len(self.doc.cues)), True)

    def _run(self, with_terms: bool, with_text: bool):
        """Terim araştırma ve/veya çeviri. Çeviri yarıda kalmışsa yalnızca kalan satırlar çevrilir."""
        llm = self._llm()
        if not llm:
            return
        cues = self.doc.cues
        only = [i for i, c in enumerate(cues) if not c.target]
        if with_text and not only:
            if not self._ask("Yeniden çevir", "Tüm satırlar çevrilmiş. Hepsi baştan çevrilsin mi? "
                                              "Geri al ile eski hâline dönebilirsin."):
                return
            only = list(range(len(cues)))
        if with_terms and not self._confirm_cost():
            return
        if with_text:
            self._push_undo()
        token = config.get_secret("x_token")
        title, media, terms = self._current_title(), self.media, list(self.terms)
        imported, s, store = list(self.imported), copy.copy(self.settings), self.glossary
        s.extra_prompt = studio.style_notes(s.extra_prompt, self.doc.profiles)
        library, anisub = self.library, config.get_secret("anisub_token")

        def job(progress, cancelled, partial):
            self._wire(llm, cancelled, progress)
            chosen, found = terms, media
            if with_terms:
                scale = 35 if with_text else 100
                ev = pipeline.research(cues, title, media, imported, terms, s, llm, token,
                                       lambda p, m: progress(p * scale // 100, m), cancelled, glossary=store,
                                       library=library, anisub_token=anisub)
                partial(ev)
                chosen, found = ev.terms, ev.media
            if with_text:
                base = 35 if with_terms else 0
                translate(llm, cues, honorifics.active_terms(chosen, s.honorifics), found, title,
                          lambda p, m: progress(base + p * (100 - base) // 100, m), cancelled, only,
                          on_batch=partial, extra=s.extra_prompt,
                          honorifics=honorifics.build(s.honorifics, found.names if found else (), chosen))
            return llm.tokens

        def finish(tokens: int):
            self._show_all()
            if with_text:
                spare = f" Yedek model kullanıldı: {llm.model}." if llm.model != llm.main else ""
                self.message.setText(f"Çeviri hazır ({llm.requests} istek, {tokens} token).{spare} "
                                     "Kontrol sekmesindeki satırlara bak.")
                if llm.warning:
                    QMessageBox.information(self, "Çeviri tamam, küçük bir eksik var", llm.warning)

        self.meter = llm
        self._start(job, finish, self._partial)

    def _partial(self, result):
        if isinstance(result, pipeline.Evidence):
            self._terms_ready(result)
            return
        self.filling = True
        for i, text in result.items():
            self.doc.cues[i].target = text
            self.cue_table.item(i, 2).setText(text)
        self.filling = False
        self._changed()

    def _terms_ready(self, ev: pipeline.Evidence):
        self.media, self.terms = ev.media, ev.terms
        self._fill_terms()
        self._changed()
        parts = [f"{k}: {v}" for k, v in ev.posts.items()]
        if ev.cost:
            parts.append(f"X maliyeti ≈ ${ev.cost:.2f}")
        text = f"{len(self.terms)} terim. Okunan yazı: " + (", ".join(parts) or "yok")
        if ev.old:
            text += ". Eski çeviri: " + ", ".join(f"{who} ({n} satır)" for who, n in ev.old.items())
        topics = "".join(f"<li>{escape(s)}: {escape(t)}</li>" for s, ts in ev.topics.items() for t in ts)
        warnings = "".join(f"<p>⚠ {escape(w)}</p>" for w in ev.warnings)
        self.message.setText(text)
        self.detail.setHtml(f"<p>{escape(text)}</p>{warnings}" + (f"<p>Okunan konular:</p><ul>{topics}</ul>"
                                                                  if topics else ""))

    def add_term(self):
        source, ok = QInputDialog.getText(self, "Terim ekle", "Altyazıda geçen biçimi:")
        source = source.strip()
        if not ok or not source:
            return
        target, ok = QInputDialog.getText(self, "Terim ekle", f"'{source}' için Türkçe karşılık:")
        target = target.strip()
        if ok and target:
            self._add_terms([Term(source, [target], target, chosen=target, status=MANUAL)])

    def _add_terms(self, new: list[Term]):
        names = {t.source for t in new}
        self.terms = new + [t for t in self.terms if t.source not in names]
        self.glossary.update(self._series(), self._current_title(), new)
        self._fill_terms()
        self._changed()

    def delete_term(self):
        rows = {i.row() for i in self.term_table.selectedIndexes()}
        for i in rows:
            self.glossary.remove(self._series(), self.terms[i].source)
        self.terms = [t for i, t in enumerate(self.terms) if i not in rows]
        self._fill_terms()
        self._changed()

    def import_old_subs(self):
        """Dosyalar serinin adına kaydedilir, sonraki bölümlerde de kullanılır."""
        if not self._current_title():
            QMessageBox.information(self, "Anime adı gerekli", "Önce anime adını yaz. Eski çeviriler o seriye eklenir.")
            return
        exts = " ".join("*" + e for e in sorted(subs.SUB_EXTS | oldsubs.ARCHIVES))
        names, _ = QFileDialog.getOpenFileNames(self, "Bu serinin eski Türkçe çevirileri", "", f"Altyazı ({exts})")
        if not names:
            return
        try:
            added = self.library.add_files(self._series(), names)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Dosya okunamadı", str(exc))
            return
        self.message.setText(f"{len(added)} eski çeviri eklendi ({sum(len(s.lines) for s in added)} satır). "
                             "Saymak için terimleri araştır.")

    def import_posts(self):
        name, _ = QFileDialog.getOpenFileName(self, "Türkçe gönderi dosyası", "", "Metin veya CSV (*.txt *.csv)")
        if not name:
            return
        try:
            posts = sources.import_file(name)
        except (OSError, UnicodeDecodeError, sources.SourceError) as exc:
            QMessageBox.warning(self, "Dosya okunamadı", str(exc))
            return
        self.imported += posts
        self.message.setText(f"{len(posts)} yazı eklendi (toplam {len(self.imported)}). "
                             "Saymak için terimleri araştır.")

    def import_terms(self):
        name, _ = QFileDialog.getOpenFileName(self, "Sözlük seç", "", "CSV (*.csv)")
        if not name:
            return
        try:
            self._add_terms(glossary.import_csv(name))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            QMessageBox.warning(self, "Sözlük okunamadı", str(exc))

    def export_terms(self):
        name, _ = QFileDialog.getSaveFileName(self, "Sözlüğü kaydet", "sozluk.csv", "CSV (*.csv)")
        if name:
            glossary.export_csv(self.terms, name)
            self.message.setText(f"Sözlük kaydedildi: {Path(name).name}")

    def _fill_terms(self):
        self.term_table.setRowCount(len(self.terms))
        for row, t in enumerate(self.terms):
            self.term_table.setItem(row, 0, _cell(t.source))
            box = QComboBox(editable=True)
            box.addItems(t.variants)
            box.setCurrentText(t.chosen)
            box.activated.connect(lambda _, term=t, b=box: self._pick(term, b.currentText()))
            box.lineEdit().editingFinished.connect(lambda term=t, b=box: self._pick(term, b.currentText()))
            self.term_table.setCellWidget(row, 1, box)
            item = _cell(self._status_text(t))
            colors = {STRONG: "#66dcc3", WEAK: "#c0c6d6", MIXED: "#ffd18c", MANUAL: "#91b9ff"} if self.settings.dark_mode else STATUS_COLOR
            item.setForeground(QColor(colors.get(t.status,"#8a8f98")))
            self.term_table.setItem(row, 2, item)
        self.term_table.resizeRowsToContents()
        self._show_term()

    def _status_text(self, t: Term) -> str:
        if t not in self._active_terms():
            return "saygı eki, aynen yazılır"
        text = t.status if t.status == MANUAL or not t.total else \
            f"{t.status} ({t.evidence(t.chosen)}/{t.total})"
        return text + (" · önceki bölüm" if t.saved else "")

    def _pick(self, term: Term, value: str):
        value = value.strip()
        if not value or value == term.chosen or term not in self.terms:
            return
        term.chosen, term.status, term.saved = value, MANUAL, False
        if value not in term.variants:
            term.variants.append(value)
        item = self.term_table.item(self.terms.index(term), 2)
        item.setText(self._status_text(term))
        item.setForeground(QColor(STATUS_COLOR[MANUAL]))
        self.glossary.update(self._series(), self._current_title(), [term])
        self._show_term()
        self._changed()

    def _show_term(self):
        rows = sorted({i.row() for i in self.term_table.selectedIndexes()})
        if not rows or rows[0] >= len(self.terms):
            self.detail.clear()
            return
        t = self.terms[rows[0]]
        html = [f"<b>{escape(t.source)}</b> {escape(t.note)}<br><br>"]
        if t.counts:
            html.append("<table cellpadding=3><tr><th align=left>Karşılık</th><th>İzleyici</th><th>Eski çeviri</th>"
                        "<th>Diğer dil</th></tr>")
            for v in sorted(t.counts, key=t.evidence, reverse=True):
                cells = (t.counts[v], t.old.get(v, 0) if t.old else "-", t.foreign.get(v, 0))
                html.append(f"<tr><td>{escape(v)}</td>" + "".join(f"<td align=right>{c}</td>" for c in cells) + "</tr>")
            html.append("</table>")
        if t.status == WEAK:
            html.append("<p>Türkçe kullanım az, bu yüzden LLM önerisi seçildi. Kontrol et.</p>")
        elif t.status != MANUAL and t.chosen in t.common:
            html.append("<p>Bu söz günlük dilde de sık geçer, sayısı şişmiş olabilir. Kontrol et.</p>")
        for p in t.examples[:5]:
            link = f' <a href="{escape(p.url)}">aç</a>' if p.url.startswith("https://") else ""
            html.append(f"<p>“{escape(p.text[:220])}” ({escape(p.source)}){link}</p>")
        self.detail.setHtml("".join(html))

    # --- satırlar ---

    def _show_all(self):
        self._fill_cues()
        self._fill_terms()
        self._check()
        self._refresh()

    def _fill_cues(self):
        self.filling = True
        self.cue_table.setRowCount(len(self.doc.cues))
        for row, c in enumerate(self.doc.cues):
            cells = (_cell(("♪ " if c.song else "") + subs.format_time(c.start)),
                     _cell(self._original(c), editable=True), _cell(c.target, editable=True), _cell("–"))
            cells[3].setTextAlignment(Qt.AlignCenter)
            for column, item in enumerate(cells):
                if c.song:
                    item.setForeground(QBrush(SONG))
                self.cue_table.setItem(row, column, item)
        self.cue_table.resizeRowsToContents()
        self.filling = False
        self.player.set_cues(self.doc.cues)
        self._filter(self.search.text())
        if self.doc.cues and not self._rows():
            self.cue_table.blockSignals(True)
            self.cue_table.selectRow(0)
            self.cue_table.blockSignals(False)

    @staticmethod
    def _original(cue: Cue) -> str:
        """Şarkıda ekrana gelen Latin harfli söz ilk satırda, Japoncası altında görünür."""
        return f"{cue.romaji}\n{cue.source}" if cue.song and cue.romaji != cue.source else cue.source

    def _edit_lyric(self, cue: Cue, text: str):
        """Japoncası değiştiyse Latin harflisi yeniden yazılır, yalnızca Latin harflisi değiştiyse o saklanır."""
        japanese = "\n".join(x for x in text.split("\n") if romaji.has_japanese(x)).strip()
        latin = "\n".join(x for x in text.split("\n") if not romaji.has_japanese(x)).strip()
        if japanese and japanese != cue.source and latin in ("", cue.romaji):
            latin = romaji.romanize(japanese)
        cue.source, cue.romaji = japanese or latin, latin or romaji.romanize(japanese)

    def _rows(self) -> list[int]:
        return sorted({i.row() for i in self.cue_table.selectedIndexes()})

    def _cue_edited(self, item: QTableWidgetItem):
        if self.filling or item.column() not in (1,2):
            return
        cue, original = self.doc.cues[item.row()], item.column() == 1
        if item.text() == (self._original(cue) if original else cue.target):
            return
        self._push_undo()
        if not original:
            cue.target = item.text()
        elif cue.song:
            self._edit_lyric(cue, item.text())
            self.filling = True
            item.setText(self._original(cue))
            self.filling = False
        else:
            cue.source = item.text()
        self.cue_table.resizeRowToContents(item.row())
        self.player.refresh()
        self._changed()

    def _filter(self, text: str):
        text = text.strip().lower()
        for row, c in enumerate(self.doc.cues):
            hidden = (bool(text) and text not in f"{c.source}\n{c.romaji}\n{c.target}\n{c.sign}\n{c.speaker}".lower())
            self.cue_table.setRowHidden(row, hidden or self.review_only.isChecked() and row not in self.review_rows)

    def _row_selected(self):
        if self.filling:
            return
        if self.selected() != self.repeat_row:
            self.stop_loop()
        self.desk_state()
        rows = self._rows()
        if len(rows) == 1 and rows[0] != self.player.row and rows[0] < len(self.doc.cues):
            self.player.seek(self.doc.cues[rows[0]].start + 1)

    def _follow(self, row: int):
        """Oynatırken çalan satırı gösterir. Kullanıcı bir şey yazıyorsa karışmaz."""
        if row < 0 or self.worker or self.repeat_row >= 0 or self.cue_table.state() == QAbstractItemView.EditingState:
            return
        if self.player.b_play.text() == "Duraklat":
            self.cue_table.blockSignals(True)
            if self.cue_table.isRowHidden(row):
                self.cue_table.blockSignals(False)
                return
            self.cue_table.selectRow(row)
            self.cue_table.blockSignals(False)
            self.desk_state()

    def _go_to(self, row: int):
        if self.review_only.isChecked() and row not in self.review_rows:
            self.review_only.setChecked(False)
        self.search.clear()
        self.cue_table.selectRow(row)
        self.player.seek(self.doc.cues[row].start + 1)
        self.cue_table.scrollToItem(self.cue_table.item(row, 0), QAbstractItemView.PositionAtCenter)

    def _push_undo(self):
        self.undo_stack.append(copy.deepcopy((self.doc.cues, self.doc.profiles, self.doc.gaps)))
        del self.undo_stack[:-UNDO_LIMIT]

    def undo(self):
        if self.undo_stack:
            self.doc.cues, self.doc.profiles, self.doc.gaps = self.undo_stack.pop()
            self._show_all()
            self._changed()

    def _edit(self, change):
        """Geri alınabilir satır işlemi."""
        self._push_undo()
        change(self.doc.cues)
        self._show_all()
        self._changed()

    def merge_rows(self):
        rows = self._rows()
        if len(rows) > 1:
            self._edit(lambda cues: subs.merge(cues, rows[0], rows[-1]))
            self.cue_table.selectRow(rows[0])

    def split_row(self):
        rows = self._rows()
        if len(rows) == 1:
            self._edit(lambda cues: subs.split(cues, rows[0]))

    def insert_row(self, start: int = -1, end: int = -1):
        """Oynatıcının durduğu yere boş satır ekler, videosuzsa seçili satırın ardına."""
        cues, rows = self.doc.cues, self._rows()
        if start < 0:
            start = self.player.player.position() if self.player.b_play.isEnabled() else \
                cues[rows[-1]].end if rows else 0
        at = next((i for i, c in enumerate(cues) if c.start > start), len(cues))
        limit = cues[at].start if at < len(cues) else start + 2000
        end = end if end > start else max(start + 500, min(start + 2000, limit))
        self._edit(lambda cues: cues.insert(at, Cue(start, end, "")))
        self.search.clear()
        self.cue_table.selectRow(at)
        self.cue_table.editItem(self.cue_table.item(at, 2))

    def mark_song(self):
        """Seçili satırların olduğu yeri şarkı yapar: istenirse yeniden dinler, yapıştırılan sözleri zamanlara eşler."""
        cues, rows = self.doc.cues, self._rows()
        if not rows:
            QMessageBox.information(self, "Satır seç", "Önce şarkının ilk ve son satırını seç (Shift ile).")
            return
        known = next((cues[i].song for i in rows if cues[i].song), "")
        if known:  # var olan şarkının tamamı
            rows = [i for i, c in enumerate(cues) if c.song == known]
        start, end = cues[rows[0]].start, max(cues[i].end for i in rows)
        if not known and end - start < 40000:  # yalnızca başı seçilmiş, opening'ler 90 saniyedir
            end = start + 90000
        half = cues[-1].end / 2
        video = self.player.path or (str(self.path) if self.path and self.path.suffix.lower() in subs.MEDIA_EXTS else "")
        d = SongDialog(known or (songs.OPENING if start < half else songs.ENDING), start, end, bool(video), bool(known), self)
        if d.exec() != QDialog.Accepted:
            return
        (start, end), kind, lyrics = d.span(), d.kind.currentData(), d.lyrics.toPlainText()
        inside = [c for c in cues if start <= (c.start + c.end) / 2 <= end]
        if not d.listen.isChecked():
            self._song_ready([Cue(c.start, c.end, c.source, c.target, song=kind, romaji=c.romaji or romaji.romanize(c.source))
                              for c in inside], start, end, lyrics)
            return
        s = copy.copy(self.settings)

        def job(progress, cancelled, partial):
            return asr.transcribe_song(video, s.whisper_model, s.audio_language, start / 1000, end / 1000, kind, progress,
                                       cancelled)
        self._start(job, lambda found: self._song_ready(found, start, end, lyrics))

    def _song_ready(self, found: list[Cue], start: int, end: int, lyrics: str):
        if not found:
            QMessageBox.information(self, "Söz bulunamadı", "Bu aralıkta söz duyulmadı. Aralığı biraz değiştirip yeniden dene.")
            return
        if lyrics.strip():
            try:
                found = songs.align(found, lyrics)
            except ValueError as exc:
                QMessageBox.warning(self, "Sözler eşleşmedi", str(exc))
                return

        def change(cues):
            cues[:] = sorted([c for c in cues if not start <= (c.start + c.end) / 2 <= end] + found, key=lambda c: c.start)
        self._edit(change)
        self.doc.gaps = [g for g in self.doc.gaps if g[1] < start or g[0] > end]
        self._go_to(self.doc.cues.index(found[0]))
        left = sum(not c.target for c in found)
        self.message.setText(f"{len(found)} dize hazır." + (" Türkçesi için Çevir'e bas." if left else ""))

    def unmark_song(self):
        rows = [i for i in self._rows() if self.doc.cues[i].song]
        if rows:
            def change(cues):
                for i in rows:
                    cues[i].song = cues[i].romaji = ""
            self._edit(change)

    def delete_rows(self):
        rows = set(self._rows())
        if rows:
            def remove(cues):
                cues[:] = [c for i, c in enumerate(cues) if i not in rows]
            self._edit(remove)

    def shift_times(self):
        value, ok = QInputDialog.getDouble(self, "Zamanları kaydır", "Saniye (geri almak için eksi yaz):", 0, -3600,
                                           3600, 2)
        if ok and value:
            ms = int(value * 1000)
            def move(cues):
                self.doc.gaps = [(a + ms, b + ms) for a, b in self.doc.gaps]
                subs.shift(cues, ms)
            self._edit(move)

    def replace_text(self):
        d = ReplaceDialog(self)
        if d.exec() != QDialog.Accepted or not d.find.text():
            return
        pattern = re.compile(re.escape(d.find.text()), 0 if d.case.isChecked() else re.I)
        to, count = d.to.text(), 0

        def change(cues):
            nonlocal count
            for c in cues:
                c.target, n = pattern.subn(lambda _: to, c.target)
                count += n
        self._edit(change)
        self.message.setText(f"{count} yer değiştirildi.")

    def retranslate(self):
        rows, llm = self._rows(), None
        if rows:
            llm = self._llm()
        if not llm:
            return
        self._push_undo()
        title, cues, terms, media = self._current_title(), self.doc.cues, self._active_terms(), self.media
        extra, suffixes = studio.style_notes(self.settings.extra_prompt, self.doc.profiles), self._honorifics()

        def job(progress, cancelled, partial):
            self._wire(llm, cancelled, progress)
            translate(llm, cues, terms, media, title, progress, cancelled, rows, on_batch=partial, extra=extra,
                      honorifics=suffixes)

        def finish(_):
            self._show_all()
            self.message.setText(f"{len(rows)} satır yeniden çevrildi.")

        self.meter = llm
        self._start(job, finish, self._partial)

    # --- kontrol ---

    def fix_issues(self):
        """Kontrol sekmesindeki satırları baştan çevirmeden, yalnızca sorunlarını söyleyerek düzelttirir."""
        self._check()
        rows, llm = self.fixable, self._llm() if self.fixable else None
        if not llm:
            return
        self._push_undo()
        cues, terms, media, suffixes = self.doc.cues, self._active_terms(), self.media, self._honorifics()

        def job(progress, cancelled, partial):
            self._wire(llm, cancelled, progress)
            return len(repair(llm, cues, {i: cues[i].target for i in rows}, terms, progress, cancelled, media, partial,
                              suffixes))

        def finish(count: int):
            self._show_all()
            left = f" {len(self.fixable)} satır kaldı, onlara elle bak." if self.fixable else ""
            self.message.setText(f"{count} satır düzeltildi.{left}")

        self.meter = llm
        self._start(job, finish, self._partial)

    def _open_gaps(self) -> list[tuple[int, int]]:
        """Ses tanımanın yazıya dökemediği konuşmalardan hâlâ satırı olmayanlar."""
        return [(a, b) for a, b in self.doc.gaps
                if not any(min(b, c.end) - max(a, c.start) > (b - a) / 3 for c in self.doc.cues)]

    def _issue_clicked(self, item: QListWidgetItem):
        gap = item.data(Qt.UserRole + 1)
        if gap:
            self.player.play_from(gap[0] - 500)
        else:
            self._go_to(item.data(Qt.UserRole))

    def _issue_opened(self, item: QListWidgetItem):
        gap = item.data(Qt.UserRole + 1)
        if gap and not self.worker:
            self.insert_row(*gap)

    def _check(self):
        found = quality.check(self.doc.cues, self._active_terms(), self._honorifics())
        self.fixable = sorted({i.row for i in found if i.code in quality.FIXABLE})
        self._refresh_fix()
        self.issues.clear()
        for start, end in self._open_gaps():
            item = QListWidgetItem(f"{subs.format_time(start)}: ses var ama yazı çıkmadı ({(end - start) / 1000:.1f} sn)")
            item.setData(Qt.UserRole + 1, (start, end))
            item.setToolTip("Tıkla: dinle. Çift tıkla: buraya satır ekle.")
            self.issues.addItem(item)
        colors: dict[int, QColor] = {}
        for issue in found:
            item = QListWidgetItem(f"{issue.row + 1}. satır: {issue.text}")
            item.setData(Qt.UserRole, issue.row)
            self.issues.addItem(item)
            serious = issue.code in ("bos", "terim", "saygi", "dil", "kisi", "ingilizce")
            if serious or issue.row not in colors:
                colors[issue.row] = BAD if serious else WARN
        scores, reasons, evidence = studio.review(self.doc.cues, self._active_terms(), found)
        self.review_rows = {i for i, why in enumerate(reasons) if why}
        self.review_only.setText(f"İncelenecekler ({len(self.review_rows)})")
        self.source_count.setText(f"Türkçe kaynak desteği    {evidence[0]} / {evidence[1]} terim" if evidence[1]
                                  else "Terim seçerek kullanım örneklerini görebilirsin.")
        count = self.issues.count()
        self.tabs.setTabText(1, f"Kontrol ({count})" if count else "Kontrol")
        self.filling = True
        for row in range(self.cue_table.rowCount()):
            self.cue_table.item(row, 2).setData(Qt.BackgroundRole, colors.get(row))
            value, why = scores[row], reasons[row]
            item = self.cue_table.item(row, 3)
            item.setText(str(value) if value is not None else "–")
            item.setToolTip("\n".join(why) or ("Kontrol kurallarına takılmadı." if value is not None else "Henüz çevrilmedi."))
            light = not self.settings.dark_mode
            color = (("#a43636" if light else "#ff9692") if value is not None and value<75 else
                     ("#975a10" if light else "#f7c17f") if why else
                     ("#056552" if light else "#64d7be") if value is not None else "#8792a6")
            item.setForeground(QBrush(QColor(color)))
        self.filling = False
        self._filter(self.search.text())
        self.desk_state()
        ok, total, _ = consistency(self.doc.cues, self._active_terms())
        self.score.setText(f"Terim tutarlılığı: %{100 * ok / total:.0f} ({ok}/{total})" if total else "")

    # --- araçlar ---

    def run_compare(self):
        llm = self._llm()
        if not llm or not self._ask("Değerlendirme raporu", "Bölüm sözlüksüz ve sözlüklü olarak iki kez çevrilecek "
                                                            "(iki kat LLM kullanımı). Devam edilsin mi?"):
            return
        reference = None
        if self._ask("Karşılaştırma", "Elinde bu bölümün insan yapımı Türkçe altyazısı var mı? Varsa chrF puanı da "
                                      "hesaplanır."):
            name, _ = QFileDialog.getOpenFileName(self, "Türkçe altyazıyı seç", "", SUB_FILTER)
            if name:
                try:
                    reference = subs.load(name).cues
                except Exception as exc:
                    QMessageBox.warning(self, "Dosya açılamadı", str(exc))
                    return
        title, cues, terms, media = self._current_title(), self.doc.cues, self._active_terms(), self.media
        extra, suffixes = self.settings.extra_prompt, self._honorifics()

        def job(progress, cancelled, partial):
            self._wire(llm, cancelled, progress)
            result = evaluate.compare(llm, cues, terms, media, title, progress, cancelled, reference, extra, suffixes)
            return evaluate.report(title, cues, terms, result, llm.model)

        self.meter = llm
        self._start(job, self._save_report)

    def _save_report(self, text: str):
        start = str(self.path.with_name("degerlendirme.md")) if self.path else "degerlendirme.md"
        name, _ = QFileDialog.getSaveFileName(self, "Raporu kaydet", start, "Markdown (*.md)")
        if name:
            Path(name).write_text(text, encoding="utf-8")
            self.message.setText(f"Rapor kaydedildi: {Path(name).name}")

    def open_batch(self):
        BatchDialog(self._current_title(), self.settings, self._llm, self.glossary, self).exec()

    def open_settings(self):
        SettingsDialog(self.settings, self).exec()
        theme.apply(self.settings.dark_mode)
        self.player.look = self.settings.look()
        self.player.refresh()
        self._fill_terms()  # saygı eki ayarı terim listesini ve kontrolü değiştirir
        self._check()

    def closeEvent(self, event):
        if self.dirty and not self._ask("Çıkış", "Kaydetmediğin değişiklikler var. Yine de çıkılsın mı?"):
            event.ignore()
            return
        running = [w for w in (self, *self.findChildren(export.VideoDialog)) if w.worker]
        if running:
            asked = self.dirty and running == [self]  # yukarıda zaten soruldu
            if not asked and not self._ask("Çıkış", "Süren iş durdurulacak. Çıkılsın mı?"):
                event.ignore()
                return
            self.hide()  # sıradaki istek bitene kadar pencere donuk görünmesin
            for w in running:
                w.worker.requestInterruption()
                w.worker.wait()
        self.player.load("")
        self._clear_autosave()
        event.accept()
