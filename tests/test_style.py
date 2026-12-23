"""Altyazının görünümü: kaydedilen .ass, fontun gömülmesi ve önizlemeyle uyumu."""
import subprocess

import numpy as np
import pysubs2
import pytest

from altyazi import config, style, subs, video
from altyazi.style import Look
from altyazi.subs import Cue, Document

TEXT = "Bugün rüzgâr arkadan esiyor.\nTam gökkuşağında gitme havası."


def saved(tmp_path, doc, look=Look(), name="a.ass"):
    subs.save(doc, tmp_path / name, look=look)
    return pysubs2.SSAFile.load(str(tmp_path / name))


def decode(lines):
    text, out = "".join(lines), b""
    for i in range(0, len(text), 4):
        part = text[i:i + 4]
        n = sum((ord(c) - 33) << (18 - 6 * k) for k, c in enumerate(part))
        out += n.to_bytes(3, "big")[:len(part) - 1]
    return out


def test_video_subtitle_carries_font_and_size(tmp_path):
    ssa = saved(tmp_path, Document([Cue(0, 1000, "x", TEXT)]))
    s = ssa.styles["Default"]
    assert (s.fontname, s.fontsize, s.marginv, ssa.info["PlayResY"]) == ("DINish SemiBold", 66, 84, "1080")
    assert ssa.events[0].text == r"{\blur4}Bugün rüzgâr arkadan esiyor.\NTam gökkuşağında gitme havası."
    raw = pysubs2.SSAFile.load(str(tmp_path / "a.ass")).fonts_opaque
    assert decode(raw["DINish-SemiBold_0.ttf"]) == style.BUNDLED["DINish SemiBold"].read_bytes()


def test_srt_stays_plain(tmp_path):
    subs.save(Document([Cue(0, 1000, "x", TEXT)]), tmp_path / "a.srt", look=Look())
    assert "{" not in (tmp_path / "a.srt").read_text(encoding="utf-8")


def test_original_signs_and_songs_keep_their_style(tmp_path):
    ssa = pysubs2.SSAFile()
    ssa.info.update(PlayResX="1280", PlayResY="720")
    ssa.styles = {"Main": pysubs2.SSAStyle(fontname="Arial", fontsize=40),
                  "Sign": pysubs2.SSAStyle(fontname="Impact", fontsize=30)}
    ssa.events = [pysubs2.SSAEvent(0, 1000, "uzun bir konuşma satırı", style="Main"),
                  pysubs2.SSAEvent(0, 1000, r"{\an8}yukarıda", style="Main"),
                  pysubs2.SSAEvent(0, 9000, r"{\pos(10,10)}DÜKKÂN tabelası uzun uzun", style="Sign")]
    out = saved(tmp_path, subs.document_from(ssa))
    assert (out.styles["Main"].fontname, out.styles["Main"].fontsize) == ("DINish SemiBold", 44)  # 66 x 720/1080
    assert (out.styles["Sign"].fontname, out.styles["Sign"].fontsize) == ("Impact", 30)
    texts = {e.plaintext: e.text for e in out.events}
    assert texts["uzun bir konuşma satırı"].startswith(r"{\blur2.66667}")
    assert texts["yukarıda"] == r"{\an8}yukarıda" and "blur" not in texts["DÜKKÂN tabelası uzun uzun"]
    again = saved(tmp_path, subs.document_from(out), name="b.ass")  # yeniden kaydedince etiket çoğalmaz
    assert sum(e.text.count("blur") for e in again.events) == 1


def test_settings_describe_the_look():
    assert config.Settings().look() == Look()
    assert config.Settings(font="Arial", font_size=50, bottom_margin=10).look() == Look("Arial", 50, margin=10)


def test_installed_font_is_embedded_too(tmp_path, monkeypatch):
    """Kullanıcının kendi kurduğu font da dosyayla gider, oynatan bilgisayarda aranmaz."""
    fonts = tmp_path / "Fonts" / "alt klasör"
    fonts.mkdir(parents=True)
    source = style.BUNDLED["Altyazi Masal"].read_bytes()
    (fonts / "benim.ttf").write_bytes(source)
    (fonts / "bozuk.ttf").write_bytes(b"x" * 40)
    monkeypatch.setattr(style, "INSTALLED", (str(tmp_path / "Fonts"),))
    monkeypatch.setattr(style, "BUNDLED", {})
    style.font_file.cache_clear()
    try:
        assert style.font_file("altyazi masal") == fonts / "benim.ttf" and style.font_file("Olmayan") is None
        doc = Document([Cue(0, 1000, "x", TEXT)])
        ssa = saved(tmp_path, doc, Look(font="Altyazi Masal"))
        assert decode(ssa.fonts_opaque["benim_0.ttf"]) == source
        assert not saved(tmp_path, doc, Look(font="Olmayan")).fonts_opaque
    finally:
        style.font_file.cache_clear()


def has_libass():
    out = subprocess.run([video._ffmpeg(), "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return " ass " in out


@pytest.mark.skipif(not has_libass(), reason="bu ffmpeg altyazı çizemiyor")
@pytest.mark.parametrize("height", [1080, 540])
def test_preview_matches_the_saved_file(tmp_path, height):
    """Önizleme (Qt) ile oynatıcıların kullandığı libass aynı yere, aynı boyutta yazmalı. Font dosyanın içinden gelir."""
    from PySide6 import QtWidgets

    from altyazi.gui import caption
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    width = height * 16 // 9
    subs.save(Document([Cue(0, 5000, "x", TEXT)]), tmp_path / "a.ass", look=Look())
    raw = subprocess.run([video._ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", f"color=gray:s={width}x{height}",
                          "-vf", "ass=a.ass", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         cwd=tmp_path, capture_output=True, check=True).stdout
    real = np.frombuffer(raw, np.uint8).reshape(height, width) > 220
    image = caption.render(TEXT, Look(), width, height)
    data = np.frombuffer(image.constBits(), np.uint8).reshape(height, image.bytesPerLine())[:, :width * 4]
    ours = data.reshape(height, width, 4)[:, :, 0] > 200  # mavi kanal: yalnızca beyaz yazı

    def box(mask):
        ys, xs = np.where(mask)
        return np.array([xs.min(), xs.max(), ys.min(), ys.max()])
    assert np.abs(box(real) - box(ours)).max() <= 6 * height / 1080 + 1
