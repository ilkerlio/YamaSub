"""Arayüzü baştan sona sahte bir LLM sunucusuyla dener (internet ve anahtar gerekmez)."""
import json
import os
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402

from yamasub import HOME, __version__, config, evaluate, gui, pipeline, project, songs, sources, subs, video  # noqa: E402
from yamasub.gui import dialogs, export, window  # noqa: E402
from yamasub.llm import LLM  # noqa: E402

EXAMPLES = Path(__file__).parent.parent / "ornek"
TERMS = {"terms": [
    {"source": "仲間", "variants": ["nakama", "yoldaş", "arkadaş"], "suggested": "yoldaş", "note": "Ekip bağı",
     "everyday": ["arkadaş"]},
    {"source": "霊圧", "variants": ["reiatsu", "ruhsal baskı"], "suggested": "reiatsu", "note": "Güç kavramı"},
    {"source": "先輩", "variants": ["senpai", "abi"], "suggested": "abi", "note": "Hitap", "everyday": ["abi"]},
    {"source": "隊長", "variants": ["kaptan", "komutan"], "suggested": "kaptan", "note": "Unvan"}]}
LINES = {"俺たちは仲間だ。": "Biz {仲間}yız.", "仲間を見捨てることはできない。": "{仲間}larımızı yüzüstü bırakamayız.",
         "先輩、霊圧が消えました。": "{先輩}, {霊圧} kayboldu.", "この霊圧…まさか、隊長か？": "Bu {霊圧}... Yoksa {隊長} mı?",
         "ハルカさん、逃げてください！": "Haruka-san, lütfen kaçın!", "逃げない。仲間がいるからな。": "Kaçmam. Çünkü dostlarım var."}


class Handler(BaseHTTPRequestHandler):
    status = 200
    busy: set = set()  # bu modeller 503 döner
    repairs: dict = {}  # özgün satır -> düzeltilmiş metin
    systems: list = []

    def do_GET(self):
        self.reply({"data": [{"id": "models/test-model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        req = json.loads(body["messages"][1]["content"])
        Handler.systems.append(body["messages"][0]["content"])
        if body["model"] in Handler.busy:
            return self.reply({}, 503)
        g = {x["source"]: x["target"] for x in req.get("glossary", [])}
        fill = lambda text: re.sub(r"\{(.+?)\}", lambda m: g.get(m.group(1), {"先輩": "senpai"}.get(m.group(1), "???")), text)
        fill = lambda text, fill=fill: fill(text)[:1].upper() + fill(text)[1:]
        if "subtitle" in req:
            answer = {"terms": [t for t in TERMS["terms"] if t["source"] not in req["known"]]}
        elif "problems" in req["lines"][0]:
            answer = {"lines": [{"id": l["id"], "text": Handler.repairs[l["source"]]} for l in req["lines"]
                                if l["source"] in Handler.repairs]}  # düzeltilemeyen satır kullanıcıya kalır
        else:
            answer = {"lines": [{"id": l["id"], "text": fill(LINES.get(l["text"], "Çeviri."))} for l in req["lines"]]}
        self.reply({"usage": {"total_tokens": 100}, "choices": [{"message": {"content": json.dumps(answer)}}]})

    def reply(self, obj, status=None):
        data = json.dumps(obj).encode()
        self.send_response(status or Handler.status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def wait(busy, ms=60000):
    loop, timer, late = QEventLoop(), QTimer(), []
    timer.timeout.connect(lambda: busy() or loop.quit())
    timer.start(10)
    QTimer.singleShot(ms, lambda: (late.append(1), loop.quit()))
    loop.exec()
    assert not busy(), "iş zamanında bitmedi"


def shot(widget, name):
    if os.environ.get("SHOTS"):
        QtWidgets.QApplication.processEvents()
        widget.grab().save(f"{os.environ['SHOTS']}/{name}.png")


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Pencereyi geçici ayar klasörü ve sahte sunucuyla açar."""
    Handler.status, Handler.busy, Handler.repairs, Handler.systems = 200, set(), {}, []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("APPDATA", str(tmp_path / "ayar"))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(config, "get_secret", lambda name: "")
    qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    qt.setStyle("Fusion")
    boxes = []
    for module in (window, dialogs):
        monkeypatch.setattr(module.QMessageBox, "warning", lambda *a: boxes.append(a[-1]))
        monkeypatch.setattr(module.QMessageBox, "information", lambda *a: boxes.append(a[-1]))
        monkeypatch.setattr(module.QMessageBox, "question", lambda *a: QtWidgets.QMessageBox.Yes)
        monkeypatch.setattr(module, "LLM", lambda *a, **k: LLM(*a, sleep=lambda s: None, **k))
    config.save(config.Settings(llm_url=f"http://127.0.0.1:{server.server_port}", use_anilist=False,
                                use_forums=False, min_mentions=3))
    w = window.MainWindow()
    w.show()
    w.boxes = boxes
    yield w
    if w.worker:
        w.worker.wait()
    w.dirty = False
    w.close()
    server.shutdown()
    server.server_close()


def open_example(w):
    w.load_path(EXAMPLES / "ornek.srt")
    wait(lambda: w.worker)
    w.imported = sources.import_file(EXAMPLES / "ornek_forum.txt")


def test_name_icon_and_cover(app, monkeypatch):
    gui.dress(QtWidgets.QApplication.instance())
    assert app.windowTitle() == "YamaSub" and not QtWidgets.QApplication.windowIcon().isNull()
    assert app.player.cover.isVisible() and app.player.cover.size() == app.player.view.viewport().size()
    shown = []
    monkeypatch.setattr(window.QMessageBox, "about", lambda *a: shown.append(a[-1]))
    app.about()
    assert __version__ in shown[0] and HOME in shown[0]
    open_example(app)  # yanındaki video da açılır
    assert not app.player.cover.isVisible()


def test_full_flow(app, tmp_path, monkeypatch):
    w = app
    w.title.setText("Örnek")
    open_example(w)
    assert w.player.b_play.isEnabled()  # aynı adlı video kendiliğinden bulundu
    w.run_all()
    assert not w.b_translate.isEnabled()  # iş sürerken ikinci iş başlatılamaz
    wait(lambda: w.worker)
    picked = {t.source: (t.chosen, t.status) for t in w.terms}
    assert picked == {"仲間": ("nakama", "güçlü"), "霊圧": ("ruhsal baskı", "güçlü"), "隊長": ("kaptan", "zayıf")}
    assert w.doc.cues[4].target == "Haruka-san, lütfen kaçın!"
    assert w.doc.cues[2].target == "Senpai, ruhsal baskı kayboldu."
    assert "%83 (5/6)" in w.score.text() and w.issues.count() == 1  # son satır terimi kullanmıyor

    w.term_table.selectRow(0)
    w.player.player.setPosition(4000)
    w._go_to(1)
    wait(lambda: w.player.row != 1)
    shot(w, "ana")

    w.cue_table.item(5, 2).setText("Kaçmam. Çünkü nakamalarım var.")
    w._check()
    assert "%100" in w.score.text() and w.issues.count() == 0
    w.undo()
    assert w.doc.cues[5].target == "Kaçmam. Çünkü dostlarım var."
    box = w.term_table.cellWidget(0, 1)
    box.setCurrentText("yoldaş")
    box.activated.emit(1)
    w._check()
    assert w.terms[0].status == "elle" and "%100" not in w.score.text()

    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "x.srt"), ""))
    w.export()
    assert subs.load(tmp_path / "x.srt").cues[2].source == "Senpai, ruhsal baskı kayboldu."
    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "p"), ""))
    w.save_project()
    assert not w.dirty and len(project.load(tmp_path / "p.altyazi").terms) == 3

    # Aynı serinin sonraki bölümünde elle verilen karar korunur
    open_example(w)
    w.run_terms()
    wait(lambda: w.worker)
    assert (w.terms[0].chosen, w.terms[0].status, w.terms[0].saved) == ("yoldaş", "elle", True)
    assert not w.boxes


def test_row_editing(app, monkeypatch):
    w = app
    open_example(w)
    w.cue_table.selectRow(0)
    w.cue_table.selectionModel().select(w.cue_table.model().index(1, 0), w.cue_table.selectionModel().SelectionFlag.Select
                                        | w.cue_table.selectionModel().SelectionFlag.Rows)
    w.merge_rows()
    assert len(w.doc.cues) == 5 and w.cue_table.rowCount() == 5
    w.split_row()
    assert w.doc.cues[1].source == "仲間を見捨てることはできない。"
    w.cue_table.selectRow(5)
    w.delete_rows()
    monkeypatch.setattr(window.QInputDialog, "getDouble", lambda *a: (1.5, True))
    w.shift_times()
    assert len(w.doc.cues) == 5 and w.doc.cues[0].start == 2500
    for _ in range(4):
        w.undo()
    assert len(w.doc.cues) == 6 and w.doc.cues[0].start == 1000 and not w.undo_stack
    w.search.setText("隊長")
    assert [r for r in range(6) if not w.cue_table.isRowHidden(r)] == [3]


def test_failure_keeps_work_and_resumes(app):
    w = app
    open_example(w)
    w.doc.cues[0].target = "Elle çevrildi."
    Handler.status = 500
    w.run_translate()
    wait(lambda: w.worker)
    assert "sunucu hatası" in w.boxes[-1] and w.doc.cues[0].target == "Elle çevrildi."
    Handler.status = 200
    w.run_translate()
    wait(lambda: w.worker)
    assert w.doc.cues[0].target == "Elle çevrildi." and all(c.target for c in w.doc.cues)
    w.cue_table.selectRow(0)
    w.retranslate()
    wait(lambda: w.worker)
    assert w.doc.cues[0].target != "Elle çevrildi."


def test_recovery_after_crash(app):
    w = app
    open_example(w)
    w.cue_table.item(0, 2).setText("kaybolmasın")
    w._autosave()
    other = window.MainWindow()  # program çökmüş ve yeniden açılmış gibi
    other.offer_recovery()
    assert other.doc.cues[0].target == "kaybolmasın" and other.dirty
    other.close()
    assert not config.autosave_path().exists()


def test_batch_and_dialogs(app, tmp_path):
    w = app
    files = []
    for n in (1, 2):
        files.append(tmp_path / f"b{n}.srt")
        files[-1].write_bytes((EXAMPLES / "ornek.srt").read_bytes())
    files.append(tmp_path / "bozuk.srt")
    files[-1].write_text("altyazı değil", encoding="utf-8")
    d = dialogs.BatchDialog("Örnek", w.settings, w._llm, w.glossary, w)
    d.set_files(files)
    d.show()
    d.start_or_stop()
    wait(lambda: d.worker)
    states = [d.table.item(i, 1).text() for i in range(3)]
    assert states[0].startswith("Bitti") and states[1].startswith("Bitti") and states[2].startswith("Olmadı")
    assert len(subs.load(tmp_path / "b2.tr.srt").cues) == 6
    shot(d, "toplu")
    d.start_or_stop()
    wait(lambda: d.worker)
    assert d.table.item(0, 1).text().startswith("Atlandı")
    d.close()

    s = dialogs.SettingsDialog(w.settings, w)
    s.show()
    shot(s, "ayarlar")
    s._try_key()
    assert "1 model" in w.boxes[-1] and s.model.count() == 1
    s.extra.setPlainText("Hitapları koru")
    s.store()
    assert config.load().extra_prompt == "Hitapları koru"
    assert config.load().honorifics and config.load().fallbacks()[0] == "gemini-3.6-flash"
    assert "Listede olmayan: gemini-3.8-flash, gemini-3.6-flash, " in w.boxes[-1]


def test_report(app, tmp_path, monkeypatch):
    w = app
    open_example(w)
    w.run_terms()
    wait(lambda: w.worker)
    monkeypatch.setattr(window.QFileDialog, "getOpenFileName", lambda *a: (str(EXAMPLES / "ornek.srt"), ""))
    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "r.md"), ""))
    w.run_compare()
    wait(lambda: w.worker)
    text = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "| Sözlüksüz | %0 (0/6) |" in text and "| Sözlüklü | %83 (5/6) |" in text
    assert "3 terimin 2 tanesinde" in text and all(not c.target for c in w.doc.cues)
    assert evaluate.changed_by_community(w.terms)


def test_missing_honorific_is_flagged_and_fixed(app):
    """Eski sürümle çevrilmiş bölüm: ekler baştan çeviri yapmadan tamamlanır."""
    w = app
    open_example(w)
    for cue, text in zip(w.doc.cues, ["Biz ekibiz.", "Ekibi bırakamayız.", "Senpai, baskı kayboldu.", "Yoksa kaptan mı?",
                                      "Haruka, lütfen kaçın!", "Kaçmam."]):
        cue.target = text
    w._show_all()
    assert [i.text() for i in map(w.issues.item, range(w.issues.count()))] == [
        "5. satır: 'ハルカさん' için '-san' eki yazılmamış"]
    assert w.b_fix.isEnabled() and "1 satırı" in w.b_fix.text()
    w.tabs.setCurrentIndex(1)
    shot(w, "kontrol")
    Handler.repairs = {"ハルカさん、逃げてください！": "Haruka-san, lütfen kaçın!"}
    w.fix_issues()
    wait(lambda: w.worker)
    assert w.doc.cues[4].target == "Haruka-san, lütfen kaçın!" and w.doc.cues[0].target == "Biz ekibiz."
    assert w.message.text() == "1 satır düzeltildi." and not w.b_fix.isEnabled()
    assert len(Handler.systems) == 1 and "Nami-san" in Handler.systems[0]  # tek istek, tüm bölüm değil
    w.undo()
    assert w.doc.cues[4].target == "Haruka, lütfen kaçın!"


def test_honorifics_can_be_turned_off(app):
    w = app
    open_example(w)
    w.settings.honorifics = False
    w.run_all()
    wait(lambda: w.worker)
    assert {t.source: t.chosen for t in w.terms}["先輩"] == "senpai"  # kapalıyken hitaplar da araştırılır
    assert any("saygı eklerini (-san, -kun, -sama) yazma" in s for s in Handler.systems)
    w.doc.cues[4].target = "Haruka, kaç!"
    w._check()
    assert not any("-san" in w.issues.item(i).text() for i in range(w.issues.count()))
    w.settings.honorifics = True  # açılınca önceki 先輩 kararı sözlükten çıkar
    w._fill_terms()
    w._check()
    row = [t.source for t in w.terms].index("先輩")
    assert w.term_table.item(row, 2).text() == "saygı eki, aynen yazılır" and "5. satır" in w.issues.item(0).text()


def test_busy_model_switches_to_spare(app):
    w = app
    open_example(w)
    Handler.busy = {"gemini-3.8-flash"}
    w.run_all()
    wait(lambda: w.worker)
    assert all(c.target for c in w.doc.cues) and not w.boxes
    assert "Yedek model kullanıldı: gemini-3.6-flash." in w.message.text()


def test_half_finished_job_resumes_without_new_research(app):
    """İstek hakkı değerli: yarıda kalan işe devam ederken terimler yeniden araştırılmaz."""
    w = app
    open_example(w)
    w.run_all()
    wait(lambda: w.worker)
    assert "3 istek" in w.message.text()  # terimler + çeviri + düzeltme
    w.doc.cues[3].target = ""
    Handler.systems.clear()
    w.run_all()
    wait(lambda: w.worker)
    assert w.doc.cues[3].target and not any("terim araştırmacısısın" in s for s in Handler.systems)


def test_batch_stops_at_the_quota_and_continues(app, tmp_path):
    """Hak bitince kalan bölümler denenmez. Başlat'a yeniden basınca kaldığı yerden sürer."""
    from test_quota import FakeGemini, answer
    w, files = app, []
    for n in (1, 2, 3):
        files.append(tmp_path / f"b{n}.srt")
        files[-1].write_bytes((EXAMPLES / "ornek.srt").read_bytes())
    server = FakeGemini({"flash": (99, 20)}, {"flash": 16}, answer=answer)  # 4 istek: 1. bölüm ve 2.'nin terimleri
    d = dialogs.BatchDialog("Örnek", w.settings, lambda: server.llm("flash"), None, w)
    d.set_files(files)
    d.show()
    d.start_or_stop()
    wait(lambda: d.worker)
    states = [d.table.item(i, 1).text() for i in range(3)]
    assert states[0].startswith("Bitti") and states[1].startswith("Yarıda kaldı") and states[2] == "Bekliyor"
    assert d.windowTitle() == "Toplu işlem: 1/3 bölüm bitti." and "yenilenme saati" in w.boxes[-1]
    shot(d, "toplu_kota")
    server.log["flash"].clear()
    d.start_or_stop()
    wait(lambda: d.worker)
    assert d.windowTitle() == "Toplu işlem: 2/3 bölüm bitti." and (tmp_path / "b3.tr.srt").exists()
    d.close()


@pytest.fixture
def small_video(tmp_path):
    """Yanında altyazısı olan 12 saniyelik küçük video."""
    path = tmp_path / "bolum.mkv"
    subprocess.run([video._ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=96x54:r=12:d=12", "-c:v",
                    "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    (tmp_path / "bolum.srt").write_bytes((EXAMPLES / "ornek.srt").read_bytes())
    return path


def test_video_window(app, small_video, monkeypatch):
    w, opened = app, []
    monkeypatch.setattr(export.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())))
    w.make_video()
    assert "Önce bir video aç" in w.boxes[-1]
    w.load_path(small_video.with_suffix(".srt"))
    wait(lambda: w.worker)
    w.doc.cues[0].target = "Merhaba"
    w.make_video()
    d = w.findChild(export.VideoDialog)
    assert d.size_note.text() == "96x54 → 1920x1080" and d.model.currentData() == "clean" and d.upscale.isChecked()
    d.model.setCurrentIndex(d.model.findData("faithful"))
    d.start(True)
    shot(d, "video_suruyor")
    wait(lambda: d.worker, 60000)
    assert opened[-1].name == "altyazi-deneme.mp4" and "Bölümün tamamı yaklaşık" in d.status.text()
    with video.av.open(str(opened[-1])) as box:
        assert 9.5 < box.duration / 1e6 < 10.5
    shot(d, "video")
    d.upscale.setChecked(False)
    assert d.output.text().endswith("bolum.tr.mp4") and not d.model.isEnabled()
    d.mode.setCurrentIndex(d.mode.findData(video.NONE))
    assert not d.b_start.isEnabled() and not d.b_trial.isEnabled()  # yapılacak bir şey yok
    d.mode.setCurrentIndex(d.mode.findData(video.TRACK))
    d._start_or_stop()
    wait(lambda: d.worker, 60000)
    assert small_video.with_name("bolum.tr.mkv").exists() and d.status.text().startswith("Hazır")
    s = config.load()
    assert (s.video_mode, s.video_upscale, s.video_model) == ("track", False, "faithful")
    d.close()


def test_look_applies_to_preview_and_saved_file(app, tmp_path, monkeypatch):
    w = app
    open_example(w)
    w.doc.cues[0].target = "Merhaba"
    s = dialogs.SettingsDialog(w.settings, w)
    s.show()
    for i in range(4):
        s.findChild(QtWidgets.QTabWidget).setCurrentIndex(i)
        shot(s, f"ayar_{i}")
    assert s.font_name.currentText() == "DINish SemiBold" and s.font_size.value() == 66
    s.font_size.setValue(90)
    s.backup_url.setText("https://openrouter.ai/api/v1")
    s.store()
    monkeypatch.setattr(window.SettingsDialog, "exec", lambda self: None)
    w.open_settings()
    assert w.player.look.size == 90 and config.load().backup_url == "https://openrouter.ai/api/v1"
    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "a.ass"), ""))
    w.export()
    assert "Style: Default,DINish SemiBold,90," in (tmp_path / "a.ass").read_text(encoding="utf-8")


def test_old_translation_from_the_menu_changes_the_choice(app, tmp_path, monkeypatch):
    w = app
    open_example(w)
    old = tmp_path / "eski.srt"
    old.write_text("".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},900\nBu bizim yoldaşımız {i}.\n\n" for i in range(1, 9)),
                   encoding="utf-8")
    monkeypatch.setattr(window.QFileDialog, "getOpenFileNames", lambda *a: ([str(old)], ""))
    w.title.setText("")
    w.import_old_subs()
    assert "Önce anime adını yaz" in w.boxes[-1]
    w.title.setText("Deneme")
    w.import_old_subs()
    assert "1 eski çeviri eklendi (8 satır)" in w.message.text()
    w.run_terms()
    wait(lambda: w.worker)
    term = next(t for t in w.terms if t.source == "仲間")
    assert term.chosen == "yoldaş" and term.old["yoldaş"] == 8 and "eski.srt (8 satır)" in w.message.text()
    w.term_table.selectRow(w.terms.index(term))
    assert "Eski çeviri" in w.detail.toHtml()
    shot(w, "terim_eski")


def test_batch_can_also_make_the_videos(app, small_video):
    """Çevrilmiş bölümün yalnızca videosu, çevrilmemişin önce altyazısı sonra videosu yapılır."""
    w = app
    small_video.with_name("bolum.tr.srt").write_bytes((EXAMPLES / "ornek.srt").read_bytes())
    w.settings.video_upscale = False
    d = dialogs.BatchDialog("Örnek", w.settings, w._llm, w.glossary, w)
    d.set_files([small_video, small_video.with_name("yok.mkv")])
    d.make_video.setChecked(True)
    d.start_or_stop()
    wait(lambda: d.worker, 60000)
    assert d.table.item(0, 1).text().startswith("Video: bolum.tr.mp4") and d.table.item(1, 1).text().startswith("Olmadı")
    assert small_video.with_name("bolum.tr.mp4").exists()
    d.close()


def test_closing_the_program_stops_the_video_job(app, small_video, monkeypatch):
    w = app
    w.load_path(small_video.with_suffix(".srt"))
    wait(lambda: w.worker)
    w.make_video()
    d = w.findChild(export.VideoDialog)
    d.model.setCurrentIndex(d.model.findData("clean"))
    d.start(False)
    w.dirty = False
    monkeypatch.setattr(window.QMessageBox, "question", lambda *a: QtWidgets.QMessageBox.No)
    assert not w.close() and d.worker.isRunning()
    monkeypatch.setattr(window.QMessageBox, "question", lambda *a: QtWidgets.QMessageBox.Yes)
    assert w.close() and d.worker.isFinished()
    assert sorted(p.name for p in small_video.parent.glob("bolum*")) == ["bolum.mkv", "bolum.srt"]


# --- 1.4.0: iki kişi, şarkılar, yazısı çıkmayan konuşmalar ---

def open_mixed(w, monkeypatch, tmp_path, gaps=()):
    """Ses tanımanın döndüreceği türden bir belge: iki kişilik satır, opening ve yazısız kalan bir yer."""
    cues = [subs.Cue(0, 2000, "逃げない。仲間がいるからな。"), subs.Cue(2000, 4500, "-元気？\n-うん。"),
            subs.Cue(5000, 9000, "これは見本の文字です", song="op", romaji="Kore wa mihon no moji desu"),
            subs.Cue(9000, 12000, "Test line only", song="op", romaji="Test line only")]
    video_path = tmp_path / "bolum.mp4"
    video_path.write_bytes((EXAMPLES / "ornek.mp4").read_bytes())
    monkeypatch.setattr(pipeline, "open_document", lambda *a: (None, subs.Document(cues, gaps=list(gaps))))
    w.load_path(video_path)
    wait(lambda: w.worker)
    return cues


def test_songs_and_dialogs_in_the_window(app, tmp_path, monkeypatch):
    w = app
    LINES.update({"元気？": "İyi misin?", "うん。": "Evet.", "これは見本の文字です": "Bu yalnızca örnek bir yazı"})
    open_mixed(w, monkeypatch, tmp_path)
    assert "Opening" in w.message.text()
    assert w.cue_table.item(2, 0).text().startswith("♪") and w.cue_table.item(2, 1).text() == \
        "Kore wa mihon no moji desu\nこれは見本の文字です"
    w.run_translate()
    wait(lambda: w.worker)
    assert [c.target for c in w.doc.cues[1:]] == ["-İyi misin?\n-Evet.", "Bu yalnızca örnek bir yazı", "Test line only"]
    assert not any("satır" in w.issues.item(i).text() and "Çevrilmemiş" in w.issues.item(i).text() for i in range(w.issues.count()))
    w._go_to(2)
    wait(lambda: w.player.row != 2)
    shot(w, "sarki")

    # Latin harflisi elle düzeltilir, Japoncası değişirse yeniden yazılır
    w.cue_table.item(2, 1).setText("Kore wa mihon no MOJI desu\nこれは見本の文字です")
    assert w.doc.cues[2].romaji == "Kore wa mihon no MOJI desu" and w.doc.cues[2].source == "これは見本の文字です"
    w.cue_table.item(2, 1).setText("Kore wa mihon no MOJI desu\nこれは見本の歌です")
    assert w.doc.cues[2].romaji == "Kore wa mihon no uta desu"
    monkeypatch.setattr(window.QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "a.ass"), ""))
    w.export()
    assert "Sarki Ust" in (tmp_path / "a.ass").read_text(encoding="utf-8")


def test_mark_selected_rows_as_a_song(app, tmp_path, monkeypatch):
    w = app
    open_mixed(w, monkeypatch, tmp_path)
    w.cue_table.selectRow(2)
    w.unmark_song()
    assert not w.doc.cues[2].song and w.doc.cues[3].song
    heard, shown = [], []

    def listen(path, model, language, start, end, kind, progress, cancelled):
        heard.append((Path(path).name, start, kind))
        return songs.make_cues([(5000, 8000, "これは見本の餅です"), (8000, 12000, "二番目の業")], kind)
    monkeypatch.setattr(window.asr, "transcribe_song", listen)

    def answer(d):
        shown.append((d.listen.isChecked(), d.span()))
        d.lyrics.setPlainText("これは見本の文字です\n二番目の行")
        shot(d, "sarki-penceresi")
        return QtWidgets.QDialog.Accepted
    monkeypatch.setattr(window.SongDialog, "exec", answer)
    w.doc.cues[3].song = ""
    w.cue_table.selectRow(2)
    w.mark_song()
    wait(lambda: w.worker)
    assert shown == [(True, (5000, 95000))] and heard == [("bolum.mp4", 5.0, "op")]  # tek satır: 90 saniye önerilir
    assert [(c.source, c.song) for c in w.doc.cues[2:]] == [("これは見本の文字です", "op"), ("二番目の行", "op")]
    assert "Çevir" in w.message.text()
    w.undo()
    assert len(w.doc.cues) == 4 and not w.doc.cues[2].song


def test_speech_without_text_is_listed_and_can_be_filled(app, tmp_path, monkeypatch):
    w = app
    open_mixed(w, monkeypatch, tmp_path, gaps=[(13000, 14500), (100, 1500)])
    assert w.issues.count() == 1 and "yazı çıkmadı" in w.issues.item(0).text() and w.tabs.tabText(1) == "Kontrol (1)"
    w._issue_clicked(w.issues.item(0))
    wait(lambda: w.player.player.position() < 12400)
    assert w.player.b_play.text() == "Duraklat"  # orası çalıyor
    w._issue_opened(w.issues.item(0))
    w.player.toggle()
    added = w.doc.cues[-1]
    assert (added.start, added.end, added.source) == (13000, 14500, "")
    w.cue_table.item(4, 2).setText("Bekle!")
    w._check()
    assert added.target == "Bekle!" and not any("yazı çıkmadı" in w.issues.item(i).text() for i in range(w.issues.count()))


def test_song_settings_are_saved(app):
    w = app
    d = dialogs.SettingsDialog(w.settings, w)
    d.song_size.setValue(80)
    d.song_color.set_color("#112233")
    d.songs.setChecked(False)
    tabs = d.findChild(QtWidgets.QTabWidget)
    tabs.setCurrentIndex(tabs.count() - 1)
    d.show()
    shot(d, "sarki-ayarlari")
    d.store()
    look = config.load().look().song
    assert (look.size, look.color, config.load().songs) == (80, "#112233", False)

