"""Stüdyo: zamanlama, öneriler ve görsel isteklerin yalıtımı."""

import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QMessageBox

from yamasub import config, project, quality, scene, studio, subs
from yamasub.gui.window import MainWindow
from yamasub.llm import LLM, LLMError
from yamasub.subs import Cue, Document
from yamasub.terms import STRONG, Term

EXAMPLE = Path(__file__).parents[1] / "ornek" / "ornek.mp4"


def test_sources_do_not_equal_consistency():
    cues = [Cue(0, 1000, "駅", "Durak"), Cue(1100, 2200, "駅", "İstasyon")]
    t = Term("駅", ["Durak", "İstasyon"], chosen="Durak", counts={"İstasyon": 10})
    scores, notes, support = studio.review(cues, [t], quality.check(cues, [t]))
    assert support == (0, 1) and notes[0] and scores == [85, 55]
    t.old = {"Durak": 3}
    t.status = STRONG
    assert studio.review(cues, [t], [])[2] == (1, 1)
    assert studio.review([Cue(0, 1000, "a")], [], [])[0] == [None]


def test_scene_format_and_safety():
    found = scene.suggestion(
        {
            "signs": [{"source": "駅", "tr": "Durak"}] * 3,
            "translation": "Selam",
            "speaker": "Bilinmeyen",
            "emotion": "Şaşkın",
        },
        ["A"],
        "- x\n- y",
    )
    assert len(found.signs) == 1 and not found.choices and not found.speaker
    assert "{" not in scene.clean(r"{\pos(10,20)}")
    assert scene.suggestion({"signs": "bad", "translation": 1}).choices == ()


def test_doc_v3_back_compat_and_export(tmp_path):
    c = Cue(1000, 3000, "待て", "Bekle", speaker="Ada", tone="Sert", sign="Giriş")
    doc = Document([c], profiles={"Ada": "Kısa cümleler."})
    p = tmp_path / "test.altyazi"
    project.save(project.Project(doc), p)
    read = project.load(p).doc
    assert read.cues == doc.cues and read.profiles == doc.profiles
    for ext, token in [("ass", r"{\an8}"), ("srt", r"{\an8}"), ("vtt", "line:5%")]:
        out = tmp_path / f"test.{ext}"
        subs.save(doc, out)
        text = out.read_text(encoding="utf-8")
        assert "Giriş" in text and "Bekle" in text and token in text
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("profiles")
    for name in ("speaker", "sign", "tone"):
        data["cues"][0].pop(name)
    data["version"] = 2
    p.write_text(json.dumps(data), encoding="utf-8")
    assert project.load(p).doc.cues[0].sign == ""


def test_align_no_overlap():
    c = Cue(1000, 2500, "x")
    assert studio.align(c, 900, 2700, [(1030, 2590)], [970, 2620]) == (970, 2620)
    assert studio.align(c, 990, 2570, [(940, 2620)], []) == (990, 2570)
    assert studio.align(c, 0, 6000, [(0, 4500)], []) == (1000, 2500)


def test_real_media_and_cancel():
    raw, peaks = studio.read_audio(str(EXAMPLE), 0, "ja", lambda *args: None, lambda: False)
    assert len(peaks) > 1500 and len(raw) > 200000
    assert len(scene.frames(str(EXAMPLE), [1200, 1900, 2600])) == 3
    with pytest.raises(subs.Cancelled):
        scene.frames(str(EXAMPLE), [1000], lambda: True)
    assert len(studio.timing(str(EXAMPLE), raw, [Cue(1000, 3200, "a")], 0, lambda: False)) == 2


def test_voice_model_identical_clip():
    x = np.random.default_rng(8).normal(0, 0.05, 16000).astype(np.float32)
    cues = [Cue(0, 1000, "a", speaker="A"), Cue(1000, 2000, "b")]
    match = studio.match_voice(np.tile(x, 2), cues, 1, lambda: False)
    assert match[0][0] == "A" and match[0][1] > 0.99


class FakeHTTP:
    def __init__(self, code=200):
        self.calls = []
        self.headers = {}
        self.status_code = code

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self

    def json(self):
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"translation": "Gel.", "emotion": "Sakin", "signs": [{"source": "駅", "tr": "İstasyon"}]}
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
        }


@pytest.mark.parametrize("ocr", [True, False])
def test_visual_payload(ocr):
    http = FakeHTTP()
    llm = LLM("https://model.local/v1", "m", "k", http=http)
    c = Cue(200, 1300, "秘密", "Gizli")
    r = scene.analyze(llm, str(EXAMPLE), [c], 0, [], {}, "title", 300 if ocr else None)
    assert r.signs and c.target == "Gizli"
    url, req = http.calls[0]
    assert url == "https://model.local/v1/chat/completions" and req["allow_redirects"] is False
    parts = req["json"]["messages"][1]["content"]
    assert len(parts) == (2 if ocr else 4) and parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert ("秘密" in parts[0]["text"]) != ocr
    usage = studio.Usage()
    usage.add(llm, config.Settings(input_rate=1, output_rate=2))
    assert usage.tokens == 150 and usage.dollars == pytest.approx(0.00018)


@pytest.mark.parametrize("code", [302, 400, 429, 503])
def test_visual_never_uses_backup_or_redirect(code):
    http = FakeHTTP(code)
    llm = LLM("https://a", "m", "key", http=http, extra=[("https://backup", "other", "k")])
    with pytest.raises(LLMError):
        llm.image_json("s", "u", ["data:image/jpeg;base64,eA=="])
    assert len(http.calls) == 1 and http.calls[0][0].startswith("https://a/")


def test_interface_and_undo(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.show()
    w._opened(EXAMPLE.with_suffix(".srt"), subs.load(EXAMPLE.with_suffix(".srt")))
    w._go_to(0)
    w.doc.cues[0].target = "Eski"
    w._check()
    w.move_edges(1050, 2980)
    assert w.doc.cues[0].start == 1050
    w.undo()
    assert w.doc.cues[0].start == 1000
    w._go_to(0)
    w.b_loop.click()
    assert w.player.loop_span == (750, 3450)
    w.b_loop.click()
    assert not w.player.loop_span
    w.player.player.pause()
    w.review_only.setChecked(True)
    assert w.cue_table.isRowHidden(0)
    w.advance()
    assert w.selected() == 1
    w._go_to(0)
    assert not w.review_only.isChecked()

    def confirm():
        dlg = qt.activeModalWidget()
        if isinstance(dlg, QDialog):
            for box in dlg.findChildren(QComboBox):
                box.setCurrentIndex(1)
            dlg.accept()

    QTimer.singleShot(100, confirm)
    w.show_proposal(0, scene.Suggestion(("Yeni",), (("入口", "Giriş"),)))
    assert w.doc.cues[0].target == "Yeni" and w.doc.cues[0].sign == "Giriş"
    w.undo()
    assert w.doc.cues[0].target == "Eski" and w.doc.cues[0].sign == ""
    out = tmp_path / "qa.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(out), ""))
    w.review_report()
    assert "incelenecek" in out.read_text(encoding="utf-8")
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.No)
    w.scene_translate()
    assert w.worker is None and w.meter is None
    w.dirty = False
    w.close()


def test_memory_keeps_different_speakers_separate():
    cues = [
        Cue(0, 500, "もう", "Yeter", speaker="A"),
        Cue(500, 1200, "もう", "Artık", speaker="B"),
        Cue(1200, 2100, "もう", "", speaker="A"),
        Cue(2200, 3100, "もう", "Yeter", speaker="A"),
    ]
    assert studio.memory(cues, 2) == {"Yeter": [0, 3]}
    assert "A: Sakin" in studio.style_notes("", {"A": "Sakin"})


def test_visual_job_start_to_finish(monkeypatch):
    from PySide6.QtCore import QEventLoop

    from yamasub.gui import desk

    qt = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    window._opened(EXAMPLE.with_suffix(".srt"), subs.load(EXAMPLE.with_suffix(".srt")))
    window.settings.llm_url = "http://127.0.0.1:5001/v1"
    window.settings.vision_model = "vision-test"
    http = FakeHTTP()
    monkeypatch.setattr(desk, "LLM", lambda url, model, key: LLM(url, model, key, http=http))
    monkeypatch.setattr(window, "_ask", lambda *_: True)
    results = []
    monkeypatch.setattr(window, "show_proposal", lambda row, answer: results.append((row, answer)))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: results.append(str(args[-1])))
    for ocr in (False, True):
        window._go_to(1)
        window.scene_translate(ocr)
        loop = QEventLoop()
        timer = QTimer(interval=20)
        timer.timeout.connect(lambda loop=loop: window.worker or loop.quit())
        timer.start()
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        timer.stop()
        assert not window.worker and results[-1][0] == 1
        assert bool(results[-1][1].choices) != ocr and results[-1][1].signs
        assert window.doc.cues[1].target == ""
    assert window.usage.tokens == 300 and len(http.calls) == 2
    assert http.calls[0][1]["json"]["model"] == "vision-test"
    window.dirty = False
    window.close()
    qt.processEvents()
