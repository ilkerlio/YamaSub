"""Opening ve ending: yerini bulma, Latin harfli yazım, sözleri eşleme, çeviri ve ekrandaki görünüm.

Buradaki bütün sözler test için uydurulmuştur.
"""
import json
import subprocess

import numpy as np
import pysubs2
import pytest

from altyazi import asr, config, lines, media, pipeline, project, quality, songs, subs, translate, video, vocals, voices
from altyazi.lines import Word
from altyazi.llm import LLM
from altyazi.romaji import english, kana, only_english, romanize
from altyazi.songs import ENDING, OPENING, Library, Section
from altyazi.style import Look, SongLook
from altyazi.subs import Cue, Document
from test_core import FakeHTTP, Reply, chat

SONG = [Cue(0, 4000, "これは見本の文字です", song=OPENING, romaji="Kore wa mihon no moji desu"),
        Cue(4000, 8000, "Test line only", song=OPENING, romaji="Test line only"),
        Cue(8000, 12000, "もう一度 try again", song=OPENING, romaji="Mou ichido try again")]


# --- Latin harfli yazım ---

@pytest.mark.parametrize("text,expected", [
    ("これは見本の文字です", "Kore wa mihon no moji desu"),
    ("明日の空へ飛んで行け", "Ashita no sora e tonde ike"),
    ("星を数えた", "Hoshi wo kazoeta"),
    ("大人になっても変わらずに", "Otona ni natte mo kawarazu ni"),  # なっ + て birleşince çift t
    ("一人じゃない", "Hitori ja nai"),
    ("忘れちゃった", "Wasurechatta"),
    ("笑いながら歌い続ける", "Warainagara utaitsuzukeru"),
    ("諦めたくないんだ", "Akirametakunai nda"),
    ("今夜、こっちを向いて！", "Kon'ya, kocchi wo muite!"),
    ("メロディーとフェニックス", "Merodii to fenikkusu"),
    ("時を越えて Stand up 今すぐ", "Toki wo koete Stand up ima sugu"),
    ("Only english here", "Only english here"),
])
def test_romaji(text, expected):
    assert romanize(text) == expected


def test_kana_table():
    assert kana("しゃしゅしょちゃじゅ") == "shashushochaju"
    assert kana("ティファヴィチェ") == "tifaviche"
    assert kana("きっと") == "kitto" and kana("まっちゃ") == "maccha" and kana("スーパー") == "suupaa"


@pytest.mark.parametrize("text,words,only", [
    ("Stay here tonight", ["Stay", "tonight"], True), ("君と Fly high", ["Fly", "high"], False),
    ("Kore wa mihon no moji desu", [], False), ("Kon'ya mo matte iru", [], False),
    ("kimi to Fly high", ["Fly", "high"], False), ("これは見本", [], False), ("Don't stop", ["Don't", "stop"], True)])
def test_english_is_recognised(text, words, only):
    assert english(text) == words and only_english(text) is only


# --- yeri ---

@pytest.mark.parametrize("name,number", [
    ("[Grup] Örnek - 07 (1080p) [ABCD1234]", 7), ("Ornek.S02E11.1080p.WEB", 11), ("Örnek Bölüm 5", 5), ("12. Bölüm", 12),
    ("Örnek 2nd Season - 07v2 [BD 1080p x265 10bit]", 7), ("Ornek_EP03_[720p]", 3), ("Örnek 100 - 04", 4),
    ("Örnek 2024 - 11", 11), ("film", None), ("Ornek 05", 5)])
def test_episode_number(name, number):
    assert songs.episode_number(name) == number


@pytest.fixture
def chapters(tmp_path):
    def make(*items):
        text = ";FFMETADATA1\n" + "".join(
            f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={int(a * 1000)}\nEND={int(b * 1000)}\ntitle={t}\n" for a, b, t in items)
        (tmp_path / "m.txt").write_text(text, encoding="utf-8")
        out = tmp_path / "v.mkv"
        subprocess.run([video._ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-i",
                        str(tmp_path / "m.txt"), "-map_metadata", "1", "-t", "1400", "-c:a", "pcm_u8", str(out)], check=True)
        return str(out)
    return make


def test_chapters_by_name_and_by_length(chapters):
    found = songs.from_chapters(chapters((0, 60, "Prologue"), (60, 150, "Opening"), (150, 1200, "Part A"), (1200, 1290, "ED1")))
    assert [(s.kind, s.start, s.end) for s in found] == [(OPENING, 60, 150), (ENDING, 1200, 1290)]
    found = songs.from_chapters(chapters((0, 95, "Chapter 01"), (95, 185, "Chapter 02"), (185, 1200, "3"), (1200, 1290, "4")))
    assert [(s.kind, s.start) for s in found] == [(OPENING, 0), (ENDING, 1200)] or found[0].start == 95
    assert songs.from_chapters(chapters((0, 700, "Part A"), (700, 1400, "Part B"))) == []


def test_aniskip_is_used_only_for_the_same_cut_of_the_episode():
    body = {"found": True, "results": [
        {"interval": {"startTime": 140.1, "endTime": 230.1}, "skipType": "op", "episodeLength": 1435.7},
        {"interval": {"startTime": 1300, "endTime": 1390}, "skipType": "ed", "episodeLength": 1450.0}]}
    http = FakeHTTP(lambda *_: Reply(body=body))
    found = songs.from_aniskip(34572, 10, 1436.0, http)
    assert [(s.kind, s.start, s.end) for s in found] == [(OPENING, 140.1, 230.1)]  # ending'in süresi uymuyor
    assert http.calls[0][1].endswith("/34572/10")
    assert songs._online("Örnek - 10", 34572, 1436.0, FakeHTTP(lambda *_: Reply(404))) == []
    assert songs._online("adsız", 34572, 1436.0, FakeHTTP(lambda *_: pytest.fail("bölüm sayısı yokken sorulmaz"))) == []


def music(seconds, seed):
    """Her 0,3 saniyede değişen akorlar."""
    rng, t = np.random.default_rng(seed), np.arange(4800) / 16000
    parts = [sum(np.sin(2 * np.pi * f * t + p) * np.exp(-3 * t) for f, p in zip(rng.uniform(200, 3000, 5), rng.uniform(0, 6, 5)))
             for _ in range(int(seconds / 0.3))]
    return (0.05 * np.concatenate(parts)).astype(np.float32)


def episode(seed, at, song, length=400):
    y = music(length, seed)
    y[int(at * 16000):int(at * 16000) + len(song)] = song
    return y + np.random.default_rng(seed).normal(0, 0.003, len(y)).astype(np.float32)


def test_same_opening_is_found_in_the_next_episode(tmp_path):
    opening = music(90, 1)
    first, second = songs.fingerprint(episode(2, 30, opening)), songs.fingerprint(episode(3, 171.3, opening))
    (a, b, length), = songs.common(first, second)
    assert (a, b, length) == (pytest.approx(30, abs=0.5), pytest.approx(171.3, abs=0.5), pytest.approx(90, abs=1.5))
    assert songs.common(first, songs.fingerprint(music(400, 9))) == []

    library = Library(tmp_path / "s")
    library.add("1", first)
    section, = library.recall("2", second)  # sözleri henüz bilinmiyor, ama yeri belli
    assert section.kind == OPENING and section.start == pytest.approx(171.3, abs=0.5) and not section.cues
    library.update("1", [Cue(31000, 34000, "見本", "Örnek", song=OPENING, romaji="Mihon"), Cue(90000, 91000, "konuşma")])
    section, = library.recall("2", second)
    assert [(c.source, c.target, c.romaji) for c in section.cues] == [("見本", "Örnek", "Mihon")]
    assert section.cues[0].start == pytest.approx(172300, abs=150)
    assert library.recall("1", first) == []  # kendisiyle karşılaştırılmaz


def test_copy_of_the_same_episode_does_not_become_one_long_song(tmp_path):
    whole = songs.fingerprint(episode(2, 30, music(90, 1)))
    library = Library(tmp_path / "s")
    library.add("a", whole, [Cue(31000, 34000, "見本", song=OPENING), Cue(110000, 115000, "文字", song=OPENING)])
    section, = library.recall("b", whole)
    assert section.start == pytest.approx(16, abs=1) and section.end == pytest.approx(130, abs=1)
    library.add("a", whole)
    assert library.recall("b", whole) == []


def test_library_forgets_old_episodes_and_survives_broken_files(tmp_path):
    library = Library(tmp_path / "s")
    for n in range(songs.KEEP_EPISODES + 3):
        library.add(str(n), np.zeros(4, np.uint32))
    assert len(list(library.folder.iterdir())) == songs.KEEP_EPISODES
    (library.folder / "bozuk.npz").write_bytes(b"x")
    assert library.recall("yeni", np.zeros(4, np.uint32)) == []


def test_find_prefers_known_words_then_chapters_then_the_web(monkeypatch, tmp_path):
    chapter = Section(10, 100, OPENING, "bölüm işareti")
    web = [Section(12, 102, OPENING, "AniSkip"), Section(1300, 1390, ENDING, "AniSkip")]
    monkeypatch.setattr(songs, "from_chapters", lambda path: [chapter])
    monkeypatch.setattr(songs, "_online", lambda *a: web)
    assert [s.found for s in songs.find("a.mkv", np.zeros(9000, np.float32), None)] == ["bölüm işareti", "AniSkip"]
    known = Section(11, 101, OPENING, "önceki", [Cue(12000, 13000, "見本", song=OPENING)])
    library = Library(tmp_path)
    monkeypatch.setattr(library, "recall", lambda *a: [known])
    assert [s.found for s in songs.find("a.mkv", np.zeros(9000, np.float32), library)] == ["önceki", "AniSkip"]


# --- sözler ---

def test_verses_follow_the_singer_not_sentence_rules():
    W = Word
    said = [W(0, 1500, "青い"), W(1500, 3000, "空の"), W(3100, 4500, " 下で"), W(4500, 6000, "待つ"),
            W(6300, 8000, "ずっと", 1), W(8000, 9500, "ここで", 1),
            W(11000, 11500, " Test", 2), W(11500, 12000, " line", 2), W(12000, 13500, " only", 2)]
    assert lines.lyrics(said) == [(0, 3100, "青い空の"), (3100, 6300, "下で待つ"), (6300, 9500, "ずっとここで"),
                                  (11000, 13500, "Test line only")]


HEARD = songs.make_cues([(10000, 13000, "これは見本の餅です"), (13500, 16000, "二番目の業"), (17000, 20000, "最後の言葉")], OPENING)


@pytest.mark.parametrize("pasted", [
    "これは見本の文字です\n二番目の行\n\n最後の言葉", "Kore wa mihon no moji desu\nNibanme no gyou\nSaigo no kotoba"])
def test_pasted_words_take_the_times_of_the_heard_ones(pasted):
    out = songs.align(HEARD, pasted)
    assert [c.source for c in out] == [x for x in pasted.splitlines() if x] and all(c.song == OPENING for c in out)
    assert out[0].romaji == "Kore wa mihon no moji desu"
    for c, start in zip(out, (10000, 13300, 17000)):
        assert c.start == pytest.approx(start, abs=600)
    assert all(a.end <= b.start and a.end - a.start >= 300 for a, b in zip(out, out[1:]))


def test_words_of_another_song_are_rejected():
    with pytest.raises(ValueError, match="eşleşmedi"):
        songs.align(HEARD, "ばびぶべぼ\nぎゃぎゅぎょ\nぴゅぴゅぴゅ\nzzz xxx qqq vvv")


def test_song_is_heard_separately_from_speech(monkeypatch):
    heard = []

    class Ears:
        def __init__(self, *_):
            pass

        def hear(self, audio, clips, options, progress, note=""):
            heard.append((clips, options["hotwords"]))
            if clips == [(5.0, 11.0)]:
                return [asr.Segment([Word(5500, 8000, "見本の歌")], -0.3)], "ja"
            return [asr.Segment([Word(1000, 2500, "はい。", 0, 0.9)], -0.2)], "ja"
    monkeypatch.setattr(asr, "Listener", Ears)
    monkeypatch.setattr(asr.models, "ensure_model", lambda name, p, c: name)
    monkeypatch.setattr(asr, "_decode", lambda *a: np.zeros(20 * 16000, np.float32))
    monkeypatch.setattr(vocals, "isolate", lambda audio, *a: audio)
    speech = np.zeros(1200)
    speech[int(1 / voices.STEP):int(2.5 / voices.STEP)] = speech[int(6 / voices.STEP):int(9 / voices.STEP)] = 1
    monkeypatch.setattr(voices, "listen", lambda *a: voices.Activity(speech, []))
    doc = asr.transcribe("a", "m", "ja", "", lambda *_: None, find_songs=lambda audio: [Section(5.0, 11.0, OPENING)])
    assert [(c.source, c.song, c.romaji) for c in doc.cues] == [("はい。", "", ""), ("見本の歌", OPENING, "Mihon no uta")]
    assert heard[0][1] == asr.STYLE["ja"] and heard[1][1] is None and doc.gaps == []

    known = Section(5.0, 11.0, OPENING, cues=[Cue(5000, 7000, "見本", "Örnek", song=OPENING)])
    heard.clear()
    doc = asr.transcribe("a", "m", "ja", "", lambda *_: None, find_songs=lambda audio: [known])
    assert doc.cues[1].target == "Örnek" and len(heard) == 1  # bilinen şarkı yeniden dinlenmez


def test_songs_are_looked_for_only_in_japanese_videos(tmp_path, monkeypatch):
    monkeypatch.setattr(asr, "transcribe", lambda *a: a[-1](np.zeros(10, np.float32)) or Document())
    asked = []
    monkeypatch.setattr(songs, "find", lambda *a: asked.append(a[0]))
    for language, on in (("ja", True), ("en", True), ("ja", False)):
        pipeline.open_document(tmp_path / f"{language}{on}.mkv", config.Settings(audio_language=language, songs=on, use_anilist=False),
                               "T", None, lambda *_: None, lambda: False)
    assert [a.endswith("jaTrue.mkv") for a in asked] == [True]


# --- çeviri ---

def run(handler, cues):
    http = FakeHTTP(handler)
    return translate.translate(LLM("u", "m", "k", http), cues, [], None, "t", lambda *_: None), http


def test_english_lines_are_not_translated():
    sent = []

    def handler(url, kw):
        req, system = json.loads(kw["json"]["messages"][1]["content"]), kw["json"]["messages"][0]["content"]
        sent.append((system, req["lines"]))
        texts = {0: "Bu bir örnek yazı", 2: "Bir kez daha dene"}
        if "problems" in req["lines"][0]:
            texts = {2: "Bir kez daha try again"}
        return chat({"lines": [{"id": x["id"], "text": texts[x["id"]]} for x in req["lines"]]})
    out, _ = run(handler, SONG)
    assert out == {0: "Bu bir örnek yazı", 1: "Test line only", 2: "Bir kez daha try again"}
    assert "song" in sent[0][0] and [x["id"] for x in sent[0][1]] == [0, 2] and sent[0][1][0]["song"] is True
    assert "'try' çevrilmeden kalmalı" in sent[1][1][0]["problems"]


def test_speech_only_request_does_not_mention_songs():
    _, http = run(lambda url, kw: chat({"lines": [{"id": 0, "text": "Selam."}]}), [Cue(0, 2000, "やあ")])
    system = http.calls[0][2]["json"]["messages"][0]["content"]
    assert "opening" not in system and "[[" not in system


def test_song_rules_of_the_check():
    good = Cue(0, 4000, "これは見本", "Altmış karaktere yakın, tek satırda kalan örnek çeviri", song=OPENING)
    assert not quality.line_issues(good, []) and quality.line_issues(Cue(0, 4000, "これは見本", song=OPENING), [])[0][0] == "bos"
    assert not quality.line_issues(SONG[1], [])


# --- dosya ve görünüm ---

DONE = [Cue(**{**vars(c), "target": t}) for c, t in zip(SONG, ("Bu bir örnek yazı", "Test line only", "Bir kez daha try again"))]


def test_song_is_written_above_and_below(tmp_path):
    doc = Document([*DONE, Cue(13000, 15000, "やあ", "Selam.")])
    assert subs.save(doc, tmp_path / "a.ass", look=Look()) == 0
    ssa = pysubs2.SSAFile.load(str(tmp_path / "a.ass"))
    got = {(e.style, e.plaintext) for e in ssa.events}
    assert got == {("Sarki Ust", "Kore wa mihon no moji desu"), ("Sarki Alt", "Bu bir örnek yazı"),
                   ("Sarki Ust", "Test line only"),  # baştan sona İngilizce satır bir kez yazılır
                   ("Sarki Ust", "Mou ichido try again"), ("Sarki Alt", "Bir kez daha try again"), ("Default", "Selam.")}
    top, bottom = ssa.styles["Sarki Ust"], ssa.styles["Sarki Alt"]
    assert (top.fontname, top.fontsize, top.alignment, bottom.alignment) == ("Altyazi Masal", 94, 8, 2)
    assert (top.primarycolor.r, top.primarycolor.g, top.primarycolor.b) == (0x5c, 0x4b, 0xc9)
    assert {"AltyaziMasal-Regular_0.ttf", "DINish-SemiBold_0.ttf"} == set(ssa.fonts_opaque)
    subs.save(subs.load(tmp_path / "a.ass"), tmp_path / "b.ass", look=Look())  # yeniden kaydedince etiketler çoğalmaz
    again = pysubs2.SSAFile.load(str(tmp_path / "b.ass"))
    assert all(e.text.count("fad") == 1 for e in again.events if e.style.startswith("Sarki"))
    assert ssa.styles["Default"].fontname == again.styles["Default"].fontname == "DINish SemiBold"


def test_song_in_srt_uses_the_top_of_the_screen(tmp_path):
    subs.save(Document(DONE[:1]), tmp_path / "a.srt", look=Look())
    text = (tmp_path / "a.srt").read_text(encoding="utf-8")
    assert r"{\an8}Kore wa mihon no moji desu" in text and "\nBu bir örnek yazı" in text and "fad" not in text
    subs.save(Document(DONE[:1]), tmp_path / "a.vtt", look=Look())
    assert "line:5%\nKore wa" in (tmp_path / "a.vtt").read_text(encoding="utf-8")


def test_untranslated_lyrics_are_counted_but_not_shown_in_japanese(tmp_path):
    assert subs.save(Document(SONG), tmp_path / "a.ass", look=Look()) == 2
    assert "これは" not in (tmp_path / "a.ass").read_text(encoding="utf-8")


def test_project_keeps_songs_and_gaps_and_reads_older_files(tmp_path):
    p = project.Project(Document(DONE, gaps=[(1, 2)]), title="t")
    project.save(p, tmp_path / "a.altyazi")
    again = project.load(tmp_path / "a.altyazi")
    assert again.doc.cues == DONE and again.doc.gaps == [(1, 2)]
    data = json.loads((tmp_path / "a.altyazi").read_text(encoding="utf-8"))
    data["version"], data["cues"] = 1, [{"start": 0, "end": 1, "source": "a", "target": "b", "event": -1}]
    del data["gaps"]
    (tmp_path / "eski.altyazi").write_text(json.dumps(data), encoding="utf-8")
    assert project.load(tmp_path / "eski.altyazi").doc.cues == [Cue(0, 1, "a", "b")]


def test_line_operations_on_songs():
    cues = [Cue(**vars(c)) for c in DONE]
    subs.merge(cues, 0, 1)
    assert cues[0].song == OPENING and cues[0].romaji == "Kore wa mihon no moji desu Test line only"
    subs.split(cues, 0)
    assert all(c.song == OPENING and c.romaji for c in cues[:2])


def test_preview_matches_the_saved_song(tmp_path):
    """Önizleme ile oynatıcıların kullandığı libass aynı yere, aynı renk ve boyutta yazmalı."""
    from test_style import has_libass
    if not has_libass():
        pytest.skip("bu ffmpeg altyazı çizemiyor")
    from PySide6 import QtWidgets

    from altyazi.gui import caption
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    look = Look(song=SongLook(fade=0))
    subs.save(Document(DONE[:1]), tmp_path / "a.ass", look=look)
    raw = subprocess.run([video._ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=1920x1080", "-vf",
                          "ass=a.ass", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], cwd=tmp_path,
                         capture_output=True, check=True).stdout
    real = np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3).astype(int)
    image = caption.render_song(*subs.song_lines(DONE[0]), look.song, 1920, 1080)
    ours = np.frombuffer(image.constBits(), np.uint8).reshape(1080, 1920, 4)[:, :, 2::-1].astype(int)

    def box(picture, half):
        purple = np.abs(picture - (0x5c, 0x4b, 0xc9)).sum(2) < 40
        ys, xs = np.where(purple[half])
        return np.array([xs.min(), xs.max(), ys.min(), ys.max()])
    for half in (slice(0, 540), slice(540, 1080)):
        assert np.abs(box(real, half) - box(ours, half)).max() <= 12


def test_media_number_for_aniskip_is_saved(tmp_path):
    from altyazi import sources
    http = FakeHTTP(lambda *_: Reply(body={"data": {"Media": {
        "id": 1, "idMal": 99, "title": {"english": None, "romaji": "T", "native": None}, "characters": {"nodes": []}}}}))
    m = sources.anilist_media("t", http)
    project.save(project.Project(media=m), tmp_path / "a.altyazi")
    assert m.mal == 99 == project.load(tmp_path / "a.altyazi").media.mal


def test_real_chapter_reader_handles_files_without_chapters(tmp_path):
    out = tmp_path / "a.wav"
    subprocess.run([video._ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=2", str(out)], check=True)
    assert media.chapters(str(out)) == ([], pytest.approx(2, abs=0.1))
