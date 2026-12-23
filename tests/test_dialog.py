"""Konuşan kişiler, müziğin altındaki konuşma ve LLM'in atladığı satırlar."""
import json

import numpy as np
import pytest
from test_core import FakeHTTP, Reply, chat

from altyazi import asr, lines, quality, subs, translate, vocals, voices
from altyazi.lines import Word
from altyazi.llm import LLM
from altyazi.subs import Cue
from altyazi.voices import DIFFERENT, RATE, SAME, STEP, UNSURE, Activity


def activity(*spans, length=20.0, changes=()):
    speech = np.zeros(int(length / STEP) + 1)
    for a, b in spans:
        speech[int(a / STEP):int(b / STEP)] = 1
    return Activity(speech, list(changes))


def words(*items):
    """(başlangıç, bitiş, metin) saniye. Metin boşlukla ayrılırsa eşit süreli kelimelere bölünür."""
    out = []
    for n, (a, b, text) in enumerate(items):
        parts = text.split(" ")
        step = (b - a) / len(parts)
        out += [Word(int(1000 * (a + i * step)), int(1000 * (a + (i + 1) * step)), p, n) for i, p in enumerate(parts)]
    return out


def build(monkeypatch, said, links, **kw):
    """links: art arda gelen parçaların ilişkisi, ses modeli yerine geçer."""
    monkeypatch.setattr(voices, "relations", lambda clips, hints, cancelled: links)
    spans = [(w.start / 1000, w.end / 1000) for w in said]
    return lines.build(said, 32, activity(*spans, **kw), np.zeros(20 * RATE, np.float32))


def test_two_people_are_written_with_dashes_when_close(monkeypatch):
    said = words((1, 1.8, "やあ 元気？"), (2.1, 2.9, "うん 元気。"))
    assert [c.source for c in build(monkeypatch, said, [DIFFERENT])] == ["-やあ元気？\n-うん元気。"]


def test_two_people_get_their_own_subtitle_when_far_apart(monkeypatch):
    said = words((1, 1.8, "やあ 元気？"), (3.2, 4.0, "うん 元気。"))
    cues = build(monkeypatch, said, [DIFFERENT])
    assert [c.source for c in cues] == ["やあ元気？", "うん元気。"] and cues[1].start >= 3000


@pytest.mark.parametrize("link", [DIFFERENT, UNSURE])
def test_unpunctuated_words_of_two_people_never_share_a_line(monkeypatch, link):
    """1.3.0'daki hata: Whisper nokta koymayınca iki kişinin sözü tek cümle oluyordu."""
    said = words((1, 2.6, "この 剣は 折れない"), (2.9, 4.5, "それは 本当なのか"))
    cues = build(monkeypatch, said, [link], changes=[2.9])
    assert all("折れないそれは" not in c.source for c in cues) and len(cues) + sum("\n" in c.source for c in cues) == 2


def test_one_person_is_not_split_or_dashed(monkeypatch):
    said = words((1, 1.4, "ああ、"), (1.7, 3.0, "もう 決めたんだ。"), (3.1, 4.6, "明日 行くよ。"))
    cues = build(monkeypatch, said, [SAME, SAME])
    assert [c.source for c in cues] == ["ああ、もう決めたんだ。", "明日行くよ。"]


def test_long_sentences_are_not_squeezed_into_one_dialog(monkeypatch):
    long = "昨日の 夜は 雪が たくさん 降って 電車が 止まったんだ。"
    cues = build(monkeypatch, words((1, 4, long), (4.2, 5, "大変 だったね。")), [DIFFERENT])
    assert len(cues) == 2 and not any(c.source.startswith("-") for c in cues)


def test_quick_answer_counts_as_another_person_even_if_the_voice_is_unclear(monkeypatch):
    said = words((1, 1.6, "本当に 行くの？"), (1.8, 2.1, "ああ。"))
    assert build(monkeypatch, said, [UNSURE])[0].source == "-本当に行くの？\n-ああ。"
    assert len(build(monkeypatch, words((1, 1.6, "行くよ。"), (1.8, 2.1, "ああ。")), [UNSURE])) == 2


def test_line_starts_when_the_speech_starts(monkeypatch):
    """Whisper sessizlikten sonraki ilk kelimeyi erkenden başlatıyor."""
    monkeypatch.setattr(voices, "relations", lambda clips, hints, cancelled: [DIFFERENT])
    said = words((1, 2, "はい。"), (2, 6, "行こう。"))
    cues = lines.build(said, 32, activity((1, 2), (5.2, 6)), np.zeros(20 * RATE, np.float32))
    assert 5100 <= cues[1].start <= 5250 and cues[0].end <= cues[1].start


# --- ses modelleri ---

KALDI = [[11.446, -4.197, 0.001], [-1.336, 3.351, 0.020], [-2.125, -6.552, -0.031]]

def tone(pitch, seconds, seed=0):
    """Ses tellerine benzeyen, tonu ve ünlüsü belli yapay ses."""
    t = np.arange(int(seconds * RATE)) / RATE
    rng = np.random.default_rng(seed)
    formants = rng.uniform((300, 900, 2200), (800, 2000, 3200))
    x = sum(np.sin(2 * np.pi * pitch * k * t + k) * sum(np.exp(-((pitch * k - f) / 180) ** 2) for f in formants)
            for k in range(1, int(3800 / pitch)))
    return (0.1 * x / np.abs(x).max() * (1 + 0.3 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def test_same_or_different_person(monkeypatch):
    """Karar, benzerliğin bölümdeki diğer repliklere göre ne kadar yüksek olduğuna bakar."""
    rng = np.random.default_rng(0)
    people = rng.normal(size=(4, 192))

    def vector(who, noise):
        v = people[who] + noise * rng.normal(size=192)
        return v / np.linalg.norm(v)
    who = [0, 0, 1, 1, 2, 3, 3, 0] * 5
    vectors = iter([vector(w, 0.8) for w in who])
    monkeypatch.setattr(voices, "voice", lambda clip: next(vectors))
    clips = [np.zeros(2 * RATE, np.float32)] * len(who)
    assert voices.relations(clips, [False] * (len(who) - 1)) == [
        SAME if a == b else DIFFERENT for a, b in zip(who, who[1:])]


def test_too_short_sound_gives_no_verdict():
    a, b = tone(110, 0.2), tone(260, 1.5)
    assert voices.voice(a) is None and voices.voice(b).shape == (192,)
    assert voices.relations([a, b, b], [False, False]) == [UNSURE, SAME]
    assert voices.relations([a, b], [True]) == [DIFFERENT] and voices.relations([a], []) == []


def test_features_match_kaldi():
    """Beklenen değerler kaldi-native-fbank ile hesaplandı (80 mel, povey, dither yok, ortalama çıkarılmış)."""
    t = np.arange(RATE // 2) / RATE
    x = (0.2 * np.sin(2 * np.pi * (200 + 1500 * t) * t) + 0.01 * np.cos(2 * np.pi * 3000 * t)).astype(np.float32)
    got = voices.fbank(x)
    assert got.shape == (48, 80)
    np.testing.assert_allclose(got[[0, 20, 47]][:, [5, 20, 55]], KALDI, atol=0.01)


def test_silence_is_not_speech_and_sizes_match():
    quiet = np.zeros(33 * RATE + 77, np.float32)
    found = voices.listen(quiet)
    assert found.regions() == [] and found.changes == []
    out = vocals.isolate(quiet + 1e-4)
    assert out.shape == quiet.shape and np.isfinite(out).all()


def test_stop_request_is_heard_during_analysis():
    for job in (vocals.isolate, voices.listen):
        with pytest.raises(subs.Cancelled):
            job(np.zeros(RATE, np.float32), cancelled=lambda: True)


# --- atlanan konuşma ---

class Ears:
    """Whisper yerine geçer: sıradaki yanıtı verir."""

    def __init__(self, *answers):
        self.answers, self.heard = list(answers), []

    def hear(self, audio, clips, options, progress, note=""):
        self.heard.append(clips)
        return self.answers.pop(0), "ja"


def segment(a, b, text, sure=-0.2, each=0.9):
    return asr.Segment([Word(int(a * 1000), int(b * 1000), text, 0, each)], sure)


def test_speech_without_text_is_heard_again():
    said = words((1, 3, "はい。"))
    ears = Ears([segment(8, 9.5, "待って。"), segment(9.6, 9.9, "ご視聴ありがとうございました"),
                 segment(10, 11, "ん", each=0.1), segment(1.2, 2.8, "はい。")])
    got = asr._second_look(ears, np.zeros(20 * RATE, np.float32), activity((1, 3), (8, 11)), said, {}, lambda *_: None, [])
    assert [w.text for w in got] == ["待って。"]  # uydurma, emin olunmayan ve zaten yazılmış olan alınmadı
    assert len(ears.heard[0]) == 1 and 7.5 < ears.heard[0][0][0] < 8


def test_songs_and_short_noises_are_not_heard_again():
    ears = Ears()
    audio = np.zeros(20 * RATE, np.float32)
    assert asr._second_look(ears, audio, activity((1, 3), (5, 5.4), (8, 11)), words((1, 3, "はい。")), {},
                            lambda *_: None, [(7.5, 12)]) == [] and not ears.heard


def test_long_text_without_punctuation_is_heard_in_smaller_pieces():
    flat = segment(0, 18, "あ" * 60)
    assert asr._flat(flat) and not asr._flat(segment(0, 9, "あ" * 20 + "。" + "い" * 20))
    good = [[segment(0, 8, "あ" * 20 + "。")], [segment(9, 18, "い" * 22 + "。")]]
    quiet = activity((0, 8), (9, 18))
    out = asr._again(Ears(*good), np.zeros(20 * RATE, np.float32), quiet, flat, {}, lambda *_: None)
    assert [s.text for s in out] == ["あ" * 20 + "。", "い" * 22 + "。"]
    worse = Ears([segment(0, 8, "あ" * 40)], [])
    assert asr._again(worse, np.zeros(20 * RATE, np.float32), quiet, flat, {}, lambda *_: None) == [flat]


def test_clips_leave_songs_out():
    clips = asr._clips(activity((1, 3), (3.5, 9), (12, 14)), 20.0, [(5, 11)])
    assert clips == [(pytest.approx(0.6, abs=0.05), 5), (pytest.approx(11.6, abs=0.05), pytest.approx(14.4, abs=0.05))]


# --- çeviri ---

PAIR = [Cue(0, 2000, "ただいま。"), Cue(2000, 4000, "-元気？\n-うん。"), Cue(4000, 6000, "よし。")]


def translator(answers):
    def handler(url, kw):
        req = json.loads(kw["json"]["messages"][1]["content"])
        return chat({"lines": [{"id": x["id"], "text": answers[x["text"]]} for x in req["lines"] if x["text"] in answers]})
    return handler


def run(handler, cues, **kw):
    llm = LLM("u", "m", "k", FakeHTTP(handler), sleep=lambda s: None, **kw)
    return translate.translate(llm, cues, [], None, "t", lambda *_: None), llm


def test_each_speaker_is_translated_on_their_own():
    """LLM iki kişinin sözünü birleştiremez, çünkü ona ayrı satırlar olarak gider."""
    out, llm = run(translator({"ただいま。": "Ben geldim.", "元気？": "- İyi misin?", "うん。": "Evet,\niyiyim.", "よし。": "Tamam."}), PAIR)
    assert out == {0: "Ben geldim.", 1: "-İyi misin?\n-Evet, iyiyim.", 2: "Tamam."}
    sent = json.loads(llm.http.calls[0][2]["json"]["messages"][1]["content"])["lines"]
    assert [(x["id"], x.get("speaker")) for x in sent] == [(0, None), (1, 1), (2, 2), (3, None)]
    assert "speaker" in llm.http.calls[0][2]["json"]["messages"][0]["content"]


def test_joined_speakers_are_reported():
    cue = Cue(0, 4000, "-元気？\n-うん。", "İyi misin? Evet.")
    assert [code for code, _ in quality.line_issues(cue, [])] == ["kisi"]
    assert not quality.line_issues(Cue(0, 4000, cue.source, "-İyi misin?\n-Evet."), [])


def test_refused_line_does_not_take_the_others_with_it():
    """1.3.0'daki hata: LLM'in reddettiği tek satır yüzünden iş yarıda kalıyor, satırlar Japonca kalıyordu."""
    cues = [Cue(i * 3000, i * 3000 + 2500, f"文{i}") for i in range(300)]

    def handler(url, kw):
        req = json.loads(kw["json"]["messages"][1]["content"])
        if any(x["id"] == 130 for x in req["lines"]):
            return Reply(body={"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]})
        return chat({"lines": [{"id": x["id"], "text": f"Satır {x['id']}"} for x in req["lines"]]})
    out, llm = run(handler, cues)
    assert set(range(300)) - set(out) == {130} and "1 satırı" in llm.warning
    assert len(llm.http.calls) <= 20  # günlük hakkı tüketmeden yerini buldu


def test_other_model_translates_what_the_first_one_refuses():
    def handler(url, kw):
        req, model = json.loads(kw["json"]["messages"][1]["content"]), kw["json"]["model"]
        if model == "m" and any(x["id"] == 1 for x in req["lines"]):
            return chat({"lines": []})
        return chat({"lines": [{"id": x["id"], "text": "Tamam."} for x in req["lines"]]})
    cues = [Cue(i * 3000, i * 3000 + 2500, f"文{i}") for i in range(3)]
    out, llm = run(handler, cues, fallbacks=["yedek"])
    assert len(out) == 3 and not llm.warning


def test_exclamations_left_empty_are_asked_again():
    asked = []

    def handler(url, kw):
        req = json.loads(kw["json"]["messages"][1]["content"])
        asked.append(len(req["lines"]))
        return chat({"lines": [{"id": x["id"], "text": "" if x["text"] == "えっ" and len(asked) == 1 else "Ha?"}
                               for x in req["lines"]]})
    out, _ = run(handler, [Cue(i * 3000, i * 3000 + 2500, t) for i, t in enumerate(["やあ", "えっ", "うん"])])
    assert out[1] == "Ha?" and asked == [3, 1]


# --- satır işlemleri ---

def test_splitting_and_joining_a_dialog():
    cues = [Cue(0, 4000, "-元気？\n-うん。", "-İyi misin?\n-Evet.")]
    subs.split(cues, 0)
    assert [(c.source, c.target) for c in cues] == [("元気？", "İyi misin?"), ("うん。", "Evet.")]
    subs.merge(cues, 0, 1)
    assert cues[0].target == "İyi misin? Evet." and cues[0].source == "元気？うん。"
    assert subs.dialog("- a\n– b") == ["a", "b"] and subs.dialog("-tek") == ["-tek"]
