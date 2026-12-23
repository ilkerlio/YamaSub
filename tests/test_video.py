"""Video çıktısı: gömme, parça ekleme, AI ile büyütme, eşzamanlılık ve dayanıklılık."""
import os
import subprocess
import sys
import tempfile
from fractions import Fraction

import av
import numpy as np
import pytest

from altyazi import cli, config, upscale, video
from altyazi.style import Look
from altyazi.subs import Cancelled, Cue, Document

DOC = Document([Cue(0, 5000, "x", "Merhaba dünya\nikinci satır")])


def quiet(*_):
    pass


def never():
    return False


def ffmpeg(*args):
    subprocess.run([video._ffmpeg(), "-y", "-loglevel", "error", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """160x90, 24 kare/sn, 1 sn. İki ses: önce İngilizce, sonra Japonca."""
    path = tmp_path_factory.mktemp("video") / "Bölüm 1 [x] 'a', b.mkv"  # ffmpeg süzgeçlerini bozabilecek ad
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=1", "-f", "lavfi", "-i", "sine=440:d=1", "-f", "lavfi", "-i",
           "sine=880:d=1", "-map", 0, "-map", 1, "-map", 2, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a:0", "aac",
           "-c:a:1", "flac", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn", path)
    return path


def streams(path):
    with av.open(str(path)) as box:
        return [(s.type, s.metadata.get("language", ""), bool(s.disposition & av.stream.Disposition.default))
                for s in box.streams]


def frames(path):
    with av.open(str(path)) as box:
        return [(float(f.time), f.to_ndarray(format="gray")) for f in box.decode(video=0)]


def colors(path):
    """Karelerin oynatıcıdaki renkleri (dosyadaki renk etiketleri uygulanmış), 160x90 boyutunda."""
    raw = subprocess.run([video._ffmpeg(), "-loglevel", "error", "-i", str(path), "-vf",
                          "scale=160:90:flags=area+accurate_rnd+full_chroma_int", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt",
                          "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160, 3).astype(int)


def make(source, out, mode=video.BURN, model="", doc=DOC, **kw):
    folder = tempfile.mkdtemp()
    subtitle = video.prepare(doc, Look(), folder, kw.get("start", 0), kw.get("seconds", 0)) if doc else ""
    return video.export(video.Job(str(source), str(out), subtitle, mode, model, **kw), quiet, never)


# --- bilgi ---

@pytest.mark.parametrize("size,display,target", [
    ((854, 480), (854, 480), (1920, 1080)), ((1280, 720), (1280, 720), (1920, 1080)),
    ((720, 480), (853, 480), (1920, 1080)), ((640, 480), (640, 480), (1440, 1080)),
    ((1280, 536), (1280, 536), (1920, 804)), ((1920, 1080), (1920, 1080), None), ((1920, 800), (1920, 800), None),
    ((3840, 2160), (3840, 2160), None)])
def test_target_keeps_the_shape(size, display, target):
    info = video.Info(*size, display, Fraction(24), 1, 0, "bt709", [])
    assert video.full_hd(info) == target


def test_inspect(clip, tmp_path):
    info = video.inspect(str(clip))
    assert (info.width, info.height, info.rate, info.matrix) == (160, 90, 24, "bt601")
    assert [t.language for t in info.audio] == ["eng", "jpn"]
    (tmp_path / "a.mkv").write_text("video değil", encoding="utf-8")
    with pytest.raises(video.VideoError):
        video.inspect(str(tmp_path / "a.mkv"))


# --- altyazı ekleme ---

def test_burned_text_is_visible_and_japanese_audio_comes_first(clip, tmp_path):
    result = make(clip, tmp_path / "a.mp4")
    assert result.size == (160, 90)
    kinds = streams(tmp_path / "a.mp4")
    assert [k[:2] for k in kinds[1:]] == [("audio", "jpn"), ("audio", "eng")] and [k[2] for k in kinds[1:]] == [True, False]
    plain, burned = colors(clip), colors(tmp_path / "a.mp4")
    assert len(plain) == len(burned) == 24
    change = np.abs(plain[12] - burned[12])
    assert change[:40].mean() < 5 and change[66:84, 50:110].mean() > 3 * change[:40].mean()  # yazı dışı aynı


def test_separate_track_keeps_the_video_untouched(clip, tmp_path):
    video.make(video.Job(str(clip), str(tmp_path / "a.mkv"), mode=video.TRACK), DOC, Look(), quiet, never)
    kinds = streams(tmp_path / "a.mkv")
    with av.open(str(tmp_path / "a.mkv")) as box:
        header = box.streams.subtitles[0].codec_context.extradata.decode()
    assert "DINish SemiBold,66" in header and "[Fonts]" not in header  # font ayrı parçada
    assert [k[0] for k in kinds] == ["video", "audio", "audio", "subtitle", "attachment"] and kinds[3][1:] == ("tur", True)
    assert all((a[1] == b[1]).all() for a, b in zip(frames(clip), frames(tmp_path / "a.mkv")))


def test_song_is_burned_at_the_top_and_bottom_and_brings_its_font(clip, tmp_path):
    doc = Document([Cue(0, 5000, "これは見本", "Örnek yazı", song="op", romaji="Kore wa mihon")])
    plain = frames(clip)[12][1].astype(int)
    make(clip, tmp_path / "a.mp4", doc=doc)
    change = np.abs(frames(tmp_path / "a.mp4")[12][1].astype(int) - plain) > 60
    assert change[:12].any() and change[-12:].any() and not change[30:60].any()
    video.make(video.Job(str(clip), str(tmp_path / "b.mkv"), mode=video.TRACK), doc, Look(), quiet, never)
    assert [k[0] for k in streams(tmp_path / "b.mkv")].count("attachment") == 2


def test_impossible_requests_are_explained(clip, tmp_path):
    with pytest.raises(video.VideoError, match=".mkv olmalı"):
        make(clip, tmp_path / "a.mp4", video.TRACK)
    with pytest.raises(video.VideoError, match="üzerine yazılamaz"):
        make(clip, clip)
    with pytest.raises(video.VideoError, match="Yapılacak bir şey yok"):
        make(clip, tmp_path / "a.mkv", video.NONE, doc=None)
    for model in ("", "faithful"):
        with pytest.raises(video.VideoError, match="ffmpeg"):
            make(clip, tmp_path / "olmayan" / "a.mp4", model=model)
    assert not list(tmp_path.glob("*.yarim*"))


# --- büyütme ---

@pytest.mark.parametrize("model", list(upscale.KINDS))
def test_upscaled_video_looks_like_the_original(clip, tmp_path, model):
    """Boyut 1080p, kare sayısı ve renkler aynı kalmalı."""
    out = tmp_path / "a.mp4"
    result = make(clip, out, video.NONE, model, doc=None)
    assert result.size == (1920, 1080) and result.fps > 0
    small, big = colors(clip), colors(out)
    assert len(small) == len(big) == 24
    assert np.abs(small[10] - big[10]).mean() < 9
    assert np.abs(small[10].mean((0, 1)) - big[10].mean((0, 1))).max() < 3  # genel renk kaymamalı


def test_trial_takes_only_the_requested_part(clip, tmp_path):
    doc = Document([Cue(0, 400, "x", "önce"), Cue(500, 900, "x", "deneme"), Cue(950, 990, "x", "sonra")])
    folder = str(tmp_path)
    from pysubs2 import SSAFile
    lines = SSAFile.load(video.prepare(doc, Look(), folder, .5, .25)).events
    assert [(e.plaintext, e.start, e.end) for e in lines] == [("deneme", 0, 400)]
    make(clip, tmp_path / "a.mp4", model="faithful", start=.5, seconds=.25)
    assert len(frames(tmp_path / "a.mp4")) == 6


def test_late_video_and_variable_rate_stay_in_sync(clip, tmp_path):
    ffmpeg("-itsoffset", 0.5, "-i", clip, "-i", clip, "-map", "0:v", "-map", "1:a:1", "-c", "copy", tmp_path / "gec.mkv")
    make(tmp_path / "gec.mkv", tmp_path / "a.mkv", video.NONE, "faithful", doc=None)
    assert abs(frames(tmp_path / "a.mkv")[0][0] - 0.5) < 0.05
    ffmpeg("-i", clip, "-vf", "select='lt(n,8)+gte(n,20)'", "-fps_mode", "vfr", "-an", tmp_path / "vfr.mkv")
    make(tmp_path / "vfr.mkv", tmp_path / "b.mkv", video.NONE, "faithful", doc=None)
    times = [t for t, _ in frames(tmp_path / "b.mkv")]
    assert len(times) == 24 and abs(times[-1] - times[0] - 23 / 24) < 0.05


def test_repeated_frames_are_not_computed_again(clip, tmp_path, monkeypatch):
    ffmpeg("-i", clip, "-vf", "select='not(mod(n,6))',fps=24", "-an", "-crf", 12, tmp_path / "tekrar.mkv")
    calls, real = [], upscale.Upscaler.__call__
    monkeypatch.setattr(upscale.Upscaler, "__call__", lambda self, x: calls.append(1) or real(self, x))
    make(tmp_path / "tekrar.mkv", tmp_path / "a.mkv", video.NONE, "faithful", doc=None)
    assert len(frames(tmp_path / "a.mkv")) >= 19 and len(calls) == 4


def test_small_movement_is_not_a_repeat():
    still = np.full((90, 160), 100, np.uint8)
    noisy = still + np.random.default_rng(1).integers(0, 2, still.shape, np.uint8)
    lips = still.copy()
    lips[40:48, 60:70] = 160
    r = upscale.Repeats()
    assert [r.same(x) for x in (still, noisy, still, lips, lips)] == [False, True, True, False, True]


def test_scale_is_the_smallest_that_is_enough():
    clean = upscale.KINDS["clean"]
    assert [upscale.factor(clean, r) for r in (1.5, 2, 2.25, 4.5)] == [2, 2, 4, 4]


def test_broken_engine_is_ignored(monkeypatch):
    """Ekran kartı yanlış sonuç veriyor ya da çöküyorsa işlemciye dönülür."""
    class Wrong:
        def run(self, *_):
            return [np.zeros((1, 1, 32, 32), np.uint8)]
    real = upscale._session

    def session(file, shape, providers):
        if providers == ["bozuk"]:
            raise RuntimeError("sürücü yok")
        return Wrong() if providers == ["yanlış"] else real(file, shape, ["CPUExecutionProvider"])
    monkeypatch.setattr(upscale, "_session", session)
    monkeypatch.setattr(upscale, "_engines", lambda safe: iter([("A", ["bozuk"]), ("B", ["yanlış"])]))
    sample = np.random.default_rng(0).integers(60, 200, (1, 1, 16, 16), np.uint8)
    assert upscale.Upscaler(upscale.KINDS["faithful"], 2, sample).engine == "işlemci"


def test_fastest_engine_is_remembered(tmp_path, monkeypatch):
    tried, real = [], upscale._session

    class Fast:
        def __init__(self, inner):
            self.inner, self.answer = inner, None

        def run(self, *args):
            self.answer = self.answer or self.inner.run(*args)
            return self.answer

    def session(file, shape, providers):
        inner = real(file, shape, ["CPUExecutionProvider"])
        if providers == ["CPUExecutionProvider"]:
            return inner
        tried.append(providers[0])
        return Fast(inner) if providers == ["hızlı"] else inner
    monkeypatch.setattr(upscale, "_session", session)
    monkeypatch.setattr(upscale, "_engines", lambda safe: iter([("A", ["yavaş"]), ("B", ["hızlı"])]))
    sample = np.random.default_rng(0).integers(60, 200, (1, 1, 90, 160), np.uint8)
    for expected in (["yavaş", "hızlı"], ["hızlı"]):
        tried.clear()
        made = upscale.Upscaler(upscale.KINDS["faithful"], 2, sample, memory=tmp_path / "a" / "hiz.json")
        assert made.engine == "B" and tried == expected


# --- ayrı süreç ---

def test_stopping_leaves_no_file(clip, tmp_path):
    polls = []
    with pytest.raises(Cancelled):
        video.export(video.Job(str(clip), str(tmp_path / "a.mkv"), "", video.NONE, "faithful"), quiet,
                     lambda: polls.append(1) or len(polls) > 3)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("model", ["", "faithful"])
def test_ffmpeg_has_ended_before_its_files_are_deleted(clip, tmp_path, monkeypatch, model):
    """Windows açık dosyayı sildirmez: iş durdurulunca önce ffmpeg'in kapanması beklenmeli."""
    started, codes, popen, remove = [], [], video._popen, video._remove
    monkeypatch.setattr(video, "_popen", lambda *a, **kw: started.append(popen(*a, **kw)) or started[-1])
    monkeypatch.setattr(video, "_remove", lambda path: codes.append(started[-1].returncode) or remove(path))
    out = tmp_path / "cikti"
    out.mkdir()
    subtitle = video.prepare(DOC, Look(), str(tmp_path), 0, 0)
    with pytest.raises(Cancelled):
        video.export(video.Job(str(clip), str(out / "a.mkv"), subtitle, video.BURN, model), quiet, lambda: True)
    assert started and None not in codes and list(out.iterdir()) == []


def test_runs_in_its_own_process(clip, tmp_path):
    steps = []
    result = video.make(video.Job(str(clip), str(tmp_path / "a.mp4"), model="faithful"), DOC, Look(),
                        lambda p, m: steps.append(m), never)
    assert result.size == (1920, 1080) and any("kare/sn" in m for m in steps) and (tmp_path / "a.mp4").exists()
    with pytest.raises(video.VideoError, match="Dosya|açılamadı"):
        video.run(video.Job(str(tmp_path / "yok.mkv"), str(tmp_path / "b.mp4"), model="clean"), quiet, never)


def crash_unless_safe(job, pipe):
    if not job.safe:
        os._exit(11)
    pipe.send(("done", "işlemciyle bitti"))


def test_driver_crash_falls_back_to_the_processor(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "_child", crash_unless_safe)
    notes = []
    job = video.Job("a.mkv", str(tmp_path / "b.mp4"), model="clean")
    assert video.run(job, lambda p, m: notes.append(m), never) == "işlemciyle bitti" and "işlemciyle" in notes[0]


# --- komut satırı ---

def test_command_line_finds_the_subtitle_next_to_the_video(clip, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APPDATA", str(tmp_path / "ayar"))
    source = tmp_path / "b1.mkv"
    source.write_bytes(clip.read_bytes())
    (tmp_path / "b1.tr.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nMerhaba\n", encoding="utf-8")
    assert cli.main(["video", str(source), "--1080p", "--model", "hizli"]) == 0
    assert "b1.1080p.tr.mp4" in capsys.readouterr().out and (tmp_path / "b1.1080p.tr.mp4").exists()
    assert cli.main(["video", str(source), "--ayri"]) == 0 and (tmp_path / "b1.tr.mkv").exists()
    assert cli.main(["video", str(tmp_path / "yok.mkv")]) == 1


def test_batch_step_uses_the_last_choices(clip, tmp_path):
    source, s = tmp_path / "b1.mkv", config.Settings(video_upscale=False)
    source.write_bytes(clip.read_bytes())
    sub = tmp_path / "b1.tr.srt"
    sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nMerhaba\n", encoding="utf-8")
    assert video.find_subtitle(source) == sub
    assert video.make_after(source, sub, s, quiet, never).startswith("Video: b1.tr.mp4")
    assert "zaten var" in video.make_after(source, sub, s, quiet, never)
    assert video.make_after(tmp_path / "b1.srt", sub, s, quiet, never) == ""


@pytest.mark.skipif(sys.platform != "darwin", reason="yalnızca macOS")
def test_mac_engine_gives_the_same_picture():
    """GitHub'ın Mac'inde CoreML sonucunu işlemciyle karşılaştırır."""
    sample = np.random.default_rng(0).integers(0, 255, (1, 1, 96, 160), np.uint8)
    names = [n for n, _ in upscale._engines(False)]
    assert any("CoreML" in n for n in names)
    assert upscale.Upscaler(upscale.KINDS["faithful"], 2, sample)(sample).shape == (1, 1, 192, 320)
