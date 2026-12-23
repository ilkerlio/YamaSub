import inspect
import json
from types import SimpleNamespace as NS

import pytest

from yamasub import (
    asr,
    config,
    evaluate,
    lines,
    media,
    oldsubs,
    pipeline,
    quality,
    sources,
    subs,
    terms,
    translate,
    voices,
)
from yamasub.llm import LLM, LLMError
from yamasub.sources import Post
from yamasub.subs import Cue
from yamasub.terms import MANUAL, MIXED, STRONG, WEAK, Term, contains, decide


class Reply:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body


def chat(obj):
    return Reply(body={"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}]})


class FakeHTTP:
    """İstekleri kaydeder, sıradaki yanıtı ya da işlevin döndürdüğünü verir."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def _call(self, method, url, kw):
        self.calls.append((method, url, kw))
        return self.handler(url, kw) if callable(self.handler) else self.handler.pop(0)

    def get(self, url, **kw):
        return self._call("GET", url, kw)

    def post(self, url, **kw):
        return self._call("POST", url, kw)


# --- terim eşleme ve karar ---

@pytest.mark.parametrize("text,term,expected", [
    ("büyük adam", "büyü", False), ("büyüyü yaptı", "büyü", True), ("kılıcını çekti", "kılıç", True),
    ("NAKAMALARINI", "nakama", True), ("nakama'yı", "nakama", True), ("IŞIK", "ışık", True),
    ("ruhsal", "ruh", False), ("ruhunu", "ruh", True), ("俺たちは仲間だ", "仲間", True),
    ("ruhsal baskısını", "ruhsal baskı", True), ("o bir kaptandır", "kaptan", True),
    ("biz nakamayız", "nakama", True), ("yoldaşlık", "yoldaş", False), ("avcıydı", "avcı", True),
])
def test_turkish_suffixes(text, term, expected):
    assert contains(text, term) is expected


def tr(*texts):
    return [Post(t, "tr", "X") for t in texts]


def test_decide_uses_majority_not_llm_suggestion():
    t = Term("仲間", ["nakama", "yoldaş"], suggested="yoldaş")
    decide(t, tr("nakama a", "nakama b", "nakamalar c", "nakama d", "yoldaş e"))
    assert (t.chosen, t.status, t.counts) == ("nakama", STRONG, {"nakama": 4, "yoldaş": 1})


def test_decide_ignores_duplicates_and_foreign_posts():
    t = Term("仲間", ["nakama", "yoldaş"], suggested="yoldaş")
    decide(t, tr("nakama! https://t.co/1", "nakama! https://t.co/2") + [Post(f"nakama en{i}", "en", "AniList") for i in range(9)])
    assert t.counts["nakama"] == 1  # aynı gönderi bir kez, yabancı dil Türkçe sayısına girmez
    assert (t.chosen, t.status, t.foreign["nakama"]) == ("yoldaş", WEAK, 9)


def test_decide_marks_close_result_as_mixed():
    t = Term("x", ["abi", "senpai"], suggested="abi")
    decide(t, tr("abi 1", "abi 2", "abi 3", "senpai 4", "senpai 5", "senpai 6"))
    assert (t.chosen, t.status) == ("abi", MIXED)


def test_decide_keeps_manual_choice():
    t = Term("x", ["a1", "b1"], chosen="b1", status=MANUAL)
    decide(t, tr(*[f"a1 {i}" for i in range(9)]))
    assert t.chosen == "b1" and t.counts["a1"] == 9


def test_everyday_word_is_never_strong():
    t = Term("先輩", ["senpai", "abi"], common=["abi"])
    decide(t, tr(*[f"abi {i}" for i in range(9)]))
    assert (t.chosen, t.status) == ("abi", MIXED)


def test_longer_variant_wins_overlap():
    assert terms.count_variants(["ruh", "ruh gücü"], "ruh gücünü topladı") == {"ruh gücü"}


# --- kaynaklar ---

def test_x_query_fits_limit():
    q = sources.x_query(["nakama", 'yol"daş'], ["One Piece"])
    assert q == '("nakama" OR "yol daş") ("One Piece") lang:tr -is:retweet'
    assert len(sources.x_query(["v" * 60] * 1 + ["w" * 60], ["t" * 200, "u" * 200, "z" * 200])) <= 512


@pytest.mark.parametrize("n,budget", [(15, 1.0), (3, 1.0), (15, 0.12), (15, 0.04), (0, 1.0), (15, 100)])
def test_x_plan_never_exceeds_budget(n, budget):
    count, per = sources.x_plan(n, budget, 0.005)
    assert count <= n and count * per * 0.005 <= budget + 1e-9
    assert per == 0 or 10 <= per <= 100


def test_import(tmp_path):
    (tmp_path / "a.txt").write_text("bir\niki\n\n\nüç", encoding="utf-8")
    (tmp_path / "b.csv").write_text('id,Metin\n1,"a, b"\n', encoding="utf-8")
    (tmp_path / "c.csv").write_text("id\n1\n", encoding="utf-8")
    assert [p.text for p in sources.import_file(tmp_path / "a.txt")] == ["bir iki", "üç"]
    assert [p.text for p in sources.import_file(tmp_path / "b.csv")] == ["a, b"]
    with pytest.raises(sources.SourceError):
        sources.import_file(tmp_path / "c.csv")


# --- LLM ---

def test_llm_retries_then_succeeds_and_reports_errors():
    waits = []
    http = FakeHTTP([Reply(429), Reply(503), chat({"a": 1})])
    assert LLM("http://x/", "m", "k", http, waits.append).json("s", "u") == {"a": 1}
    assert 30 < sum(waits) < 50  # beklerken her saniye durdurma isteğine bakar
    with pytest.raises(LLMError, match="API key"):
        LLM("http://x", "m", "gizli", FakeHTTP([Reply(401)])).json("s", "u")


def test_llm_wait_can_be_cancelled_and_respects_retry_after():
    llm = LLM("http://x", "m", "k", FakeHTTP(lambda *_: Reply(429, headers={"Retry-After": "90"})), lambda s: None)
    notes = []
    llm.on_wait = notes.append
    llm.cancelled = lambda: len(notes) > 0
    with pytest.raises(subs.Cancelled):
        llm.json("s", "u")
    assert "sn sonra yeniden denenecek" in notes[0]


def test_llm_without_json_mode_support():
    http = FakeHTTP(lambda url, kw: Reply(400) if "response_format" in kw["json"] else chat({"a": 1}))
    assert LLM("http://x", "m", "k", http, lambda s: None).json("s", "u") == {"a": 1}


def test_llm_lists_models():
    http = FakeHTTP([Reply(body={"data": [{"id": "models/b"}, {"id": "a"}]}), Reply(401)])
    llm = LLM("http://x", "", "k", http)
    assert llm.models() == ["a", "b"]
    with pytest.raises(LLMError):
        llm.models()


def translator(url, kw):
    """Sözlük verilirse uyan, verilmezse uymayan çeviri yapan sahte LLM. 1. satırı ilk seferde atlar."""
    req = json.loads(kw["json"]["messages"][1]["content"])
    if "subtitle" in req:
        return chat({"terms": [
            {"source": "仲間", "variants": ["nakama", "yoldaş"], "suggested": "yoldaş"},
            {"source": "uydurma", "variants": ["x"]}, "bozuk"]})
    gloss = {g["source"]: g["target"] for g in req["glossary"]}
    lines = [{"id": l["id"], "text": f"{gloss.get('仲間', 'arkadaş')} {l['id']}"}
             for l in req["lines"] if not (l["id"] == 1 and len(req["lines"]) > 1)]
    return chat({"lines": lines + [{"id": 999, "text": "fazlalık"}, {"id": None}]})


CUES = [Cue(i * 1000, i * 1000 + 900, f"仲間 {i}") for i in range(90)]


NAKAMA = [Term("仲間", ["nakama"], chosen="nakama")]


def run_translate(handler, cues=CUES, glossary=NAKAMA, **kw):
    http = FakeHTTP(handler)
    return translate.translate(LLM("u", "m", "k", http, batch=40), cues, glossary, None, "t", lambda *_: None, **kw), http


def test_translate_batches_and_refetches_missing_lines():
    out, http = run_translate(translator)
    assert out == {i: f"nakama {i}" for i in range(90)}
    assert len(http.calls) == 4  # 3 parça + eksik satır, düzeltilecek satır yok
    assert all(c.target == "" for c in CUES)


def test_translate_only_selected_lines_with_context():
    cues = [Cue(0, 2000, "仲間 a", "eski a"), Cue(2000, 4000, "仲間 b"), Cue(4000, 6000, "仲間 c", "eski c")]
    out, http = run_translate(translator, cues, only=[1])
    assert list(out) == [1]
    req = json.loads(http.calls[0][2]["json"]["messages"][1]["content"])
    assert req["context"] == [{"id": 0, "source": "仲間 a", "text": "eski a"},
                              {"id": 2, "source": "仲間 c", "text": "eski c"}]


def test_scattered_lines_get_their_own_neighbours():
    assert translate._context([10, 11, 12], 100) == [4, 5, 6, 7, 8, 9, 13, 14, 15]
    assert translate._context([0, 50], 52) == [1, 48, 49, 51]


def test_finished_batches_survive_a_failure():
    calls, got = [], {}

    def handler(url, kw):
        calls.append(1)
        return translator(url, kw) if len(calls) <= 2 else Reply(400)
    with pytest.raises(LLMError):
        run_translate(handler, on_batch=got.update)
    assert set(got) == set(range(80)) - {1}  # 1. satır atlanmıştı, en sonda istenecekti


def test_translate_fails_loudly_when_lines_stay_missing():
    with pytest.raises(LLMError, match="satır"):
        run_translate(lambda *_: chat({"lines": []}), CUES[:2])


def test_repair_fixes_only_bad_lines_and_rejects_worse_text():
    cues = [Cue(i * 3000, i * 3000 + 2900, "仲間だ") for i in range(3)]

    def handler(url, kw):
        req = json.loads(kw["json"]["messages"][1]["content"])
        if "problems" not in req["lines"][0]:
            return chat({"lines": [{"id": 0, "text": "nakama işte"}, {"id": 1, "text": "dost işte"},
                                   {"id": 2, "text": "dost 仲間"}]})
        assert [x["id"] for x in req["lines"]] == [1, 2] and "nakama" in req["lines"][0]["problems"][0]
        return chat({"lines": [{"id": 1, "text": "Nakamayız işte"}, {"id": 2, "text": "yine 仲間 dost"}]})
    out, _ = run_translate(handler, cues)
    assert out == {0: "nakama işte", 1: "Nakamayız işte", 2: "dost 仲間"}


def community(url, kw):
    if url == sources.X_URL:
        assert "nakama" in kw["params"]["query"] and "lang:tr" in kw["params"]["query"]
        return Reply(body={"data": [{"id": str(i), "text": f"nakama {i}", "lang": "tr"} for i in range(8)]})
    q = kw["json"]["query"]
    if "Media(" in q:
        return Reply(body={"data": {"Media": {"id": 7, "title": {"english": None, "romaji": "Test", "native": "テ"},
                     "characters": {"nodes": [{"name": {"full": "Luffy", "native": "ルフィ"}}]}}}})
    if "threads(" in q:
        return Reply(body={"data": {"Page": {"threads": [{"id": 1, "title": "Ep 1", "body": None, "siteUrl": "https://a"}]}}})
    return Reply(body={"data": {"Page": {"threadComments": [{"comment": "~!nakama!~ <b>hi</b>", "siteUrl": "https://b"}]}}})


def test_research_end_to_end():
    http = FakeHTTP(community)
    ev = pipeline.research(CUES, "Test", None, tr("yoldaş diyelim"), [], config.Settings(use_forums=False),
                           LLM("u", "m", "k", FakeHTTP(translator)), "tok", lambda *_: None, lambda: False, http)
    assert [t.source for t in ev.terms] == ["仲間"]  # uydurma ve bozuk terimler atıldı
    t = ev.terms[0]
    assert (t.chosen, t.status, t.counts) == ("nakama", STRONG, {"nakama": 8, "yoldaş": 1})
    assert t.foreign["nakama"] == 1 and ev.cost == pytest.approx(0.04)
    assert ev.posts == {"AniList": 2, "Dosya": 1, "X": 8} and not ev.warnings
    assert pipeline.hotwords(ev.media) == "ルフィ"


def test_research_survives_failed_sources():
    ev = pipeline.research(CUES, "Test", None, [], [], config.Settings(use_forums=False),
                           LLM("u", "m", "k", FakeHTTP(translator)), "tok", lambda *_: None, lambda: False,
                           FakeHTTP(lambda url, kw: Reply(403)))
    assert ev.terms[0].chosen == "yoldaş" and ev.terms[0].status == WEAK and len(ev.warnings) == 2


def test_known_terms_are_kept_and_not_asked_again(tmp_path):
    from yamasub.glossary import Glossary
    store = Glossary(tmp_path / "s.json")
    store.update("test", "Test", [Term("仲間", ["yoldaş"], chosen="yoldaş", status=MANUAL),
                                  Term("隊長", ["kaptan"], chosen="kaptan", status=STRONG)])
    llm_http = FakeHTTP(translator)
    ev = pipeline.research(CUES, "Test", None, tr(*[f"nakama {i}" for i in range(9)]), [],
                           config.Settings(use_forums=False, use_anilist=False), LLM("u", "m", "k", llm_http), "tok",
                           lambda *_: None, lambda: False, FakeHTTP([]), glossary=Glossary(tmp_path / "s.json"))
    assert [(t.source, t.chosen, t.saved) for t in ev.terms] == [("仲間", "yoldaş", True)]  # 隊長 bölümde yok
    assert ev.cost == 0  # bilinen terim için X'e para ödenmez
    assert "仲間" in json.loads(llm_http.calls[0][2]["json"]["messages"][1]["content"])["known"]


# --- altyazı dosyaları ---

def test_ass_round_trip_keeps_styles_and_position(tmp_path):
    src = tmp_path / "a.ass"
    src.write_text("[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\n"
                   "Style: Isim,Arial,42\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
                   "MarginV, Effect, Text\nComment: 0,0:00:00.00,0:00:01.00,Isim,,0,0,0,,not\n"
                   "Dialogue: 0,0:00:01.00,0:00:02.00,Isim,,0,0,0,,{\\pos(10,20)}Hello\\Nworld\n"
                   "Dialogue: 0,0:00:03.00,0:00:04.00,Isim,,0,0,0,,silinecek\n", encoding="utf-8")
    doc = subs.load(src)
    assert [c.source for c in doc.cues] == ["Hello\nworld", "silinecek"]
    del doc.cues[1]
    doc.cues[0].target = "Merhaba\ndünya"
    assert subs.save(doc, tmp_path / "b.ass") == 0
    text = (tmp_path / "b.ass").read_text(encoding="utf-8")
    assert "{\\pos(10,20)}Merhaba\\Ndünya" in text and "Isim,Arial,42" in text
    assert "silinecek" not in text and "Comment:" in text


def test_srt_from_scratch(tmp_path):
    doc = subs.Document([Cue(0, 1000, "a", "çğış"), Cue(1000, 2000, "b")])
    assert subs.save(doc, tmp_path / "x.srt") == 1
    assert [c.source for c in subs.load(tmp_path / "x.srt").cues] == ["çğış", "b"]


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_line_endings_of_other_systems(tmp_path, end):
    text = "1\n00:00:01,000 --> 00:00:02,000\nbir\niki\n\n2\n00:00:03,000 --> 00:00:04,000\ntek\n".replace("\n", end)
    (tmp_path / "x.srt").write_bytes(text.encode())
    assert [c.source for c in subs.load(tmp_path / "x.srt").cues] == ["bir\niki", "tek"]
    assert not any("\r" in line for line in oldsubs._lines(text.encode()))


def test_bilingual_export(tmp_path):
    subs.save(subs.Document([Cue(0, 1000, "a", "b")]), tmp_path / "x.srt", bilingual=True)
    assert subs.load(tmp_path / "x.srt").cues[0].source == "b\na"


def test_line_operations():
    cues = [Cue(0, 1000, "先輩、", "Senpai,"), Cue(1000, 3000, "逃げて", "kaç"), Cue(4000, 5000, "x", "y")]
    subs.merge(cues, 0, 1)
    assert (cues[0].source, cues[0].target, cues[0].end, len(cues)) == ("先輩、逃げて", "Senpai, kaç", 3000, 2)
    subs.split(cues, 0)
    assert [(c.source, c.target) for c in cues[:2]] == [("先輩、", "Senpai,"), ("逃げて", "kaç")]
    assert cues[0].end == cues[1].start and cues[1].end == 3000
    subs.shift(cues, -2000)
    assert cues[0].start == 0 and cues[2].start == 2000


# --- kalite ---

def test_wrap():
    assert quality.wrap("kısa satır") == "kısa satır"
    long = "Bunu sana daha önce söylemiştim, ama sen beni hiç dinlemedin ki"
    assert quality.wrap(long) == "Bunu sana daha önce söylemiştim,\nama sen beni hiç dinlemedin ki"
    assert quality.wrap("- Gel\n- " + "a" * 50).startswith("- Gel\n")


def test_quality_check():
    cues = [Cue(0, 3000, "仲間", "Nakama işte"), Cue(2000, 3000, "仲間", "dost"), Cue(3000, 3500, "x", "a" * 40),
            Cue(4000, 9000, "x", "bu 仲間"), Cue(9000, 9900, "x")]
    found = {(i.row, i.code) for i in quality.check(cues, NAKAMA)}
    assert found == {(0, "zaman"), (1, "terim"), (2, "hiz"), (3, "dil"), (4, "bos")}
    assert quality.check([Cue(0, 1, "x")], []) == []


def test_term_split_by_line_break_still_counts():
    assert contains("o ruhsal\nbaskıyı hissettim", "ruhsal baskı")


# --- değerlendirme ---

def test_cer():
    assert evaluate.cer("１８歳の時。", "18歳の時") == 0
    assert evaluate.cer("abcd", "abxd") == 0.25 and evaluate.cer("", "a") == 1


def test_chrf_matches_sacrebleu():
    CHRF = pytest.importorskip("sacrebleu.metrics").CHRF
    refs = ["Nakamalarımızı bırakamayız.", "Senpai, lütfen kaç!", "Evet"]
    hyps = ["Yoldaşlarımızı bırakamayız.", "Senpai kaç lütfen!", "Evet"]
    assert evaluate.chrf(refs, hyps) == pytest.approx(CHRF().corpus_score(hyps, [refs]).score, abs=0.01)
    assert evaluate.chrf(["a"], ["b"]) == 0


def test_align_by_time():
    refs = [Cue(0, 2000, "r1"), Cue(2000, 4000, "r2")]
    cues = [Cue(0, 900, ""), Cue(1000, 2100, ""), Cue(2200, 3900, ""), Cue(9000, 9900, "")]
    assert evaluate.align(refs, cues, ["a", "b", "c", "d"]) == (["r1", "r2"], ["a b", "c"])


def test_compare_and_report():
    llm = LLM("u", "m", "k", FakeHTTP(translator))
    glossary = [Term("仲間", ["nakama", "yoldaş"], "yoldaş", chosen="nakama", status=STRONG,
                     counts={"nakama": 8, "yoldaş": 1})]
    r = evaluate.compare(llm, CUES, glossary, None, "t", lambda *_: None, lambda: False,
                         [Cue(c.start, c.end, f"nakama {i}") for i, c in enumerate(CUES)])
    a, b = r.arms["Sözlüksüz"], r.arms["Sözlüklü"]
    assert (a.ok, b.ok, b.total) == (0, 90, 90) and b.chrf == 100 > a.chrf
    text = evaluate.report("Test", CUES, glossary, r, "m")
    assert "| Sözlüklü | %100 (90/90) | 100.0 |" in text and "1 terimin 1 tanesinde" in text


# --- ses tanıma ---

def test_words_to_cues():
    W = lines.Word
    cues = lines.build([W(0, 300, "やあ。"), W(300, 900, "元気"), W(900, 1200, "か？"),
                              W(5000, 5200, "あ"), W(9000, 9300, "x" * 30), W(9300, 9600, "y" * 30)], 32)
    assert [c.source for c in cues] == ["やあ。", "元気か？", "あ", "x" * 30, "y" * 30]
    assert cues[2].end == 5800  # kısa satır uzatıldı
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))


def test_long_speech_is_cut_at_a_natural_pause():
    W = lines.Word
    words = [W(i * 500, i * 500 + 500, t) for i, t in enumerate(
        ["雪や", "凍結に", "よる", "交通への", "影響、", "暴風雪や", "高波に", "警戒", "するよう", "に", "と", "言った", "人が", "いた"])]
    cues = lines.build(words, 32)
    assert cues[0].source.endswith("影響、") and "".join(c.source for c in cues) == "".join(w.text for w in words)
    assert all(c.end - c.start <= lines.MAX_MS for c in cues)
    words = [W(i * 100, i * 100 + 100, t) for i, t in enumerate(["あ" * 16, "課題", "と" * 13, "な", "って", "いた"])]
    assert [c.source for c in lines.build(words, 32)] == ["あ" * 16 + "課題" + "と" * 13 + "なっていた"]


def test_cut_does_not_fall_inside_a_word():
    W = lines.Word
    words = [W(i * 200, i * 200 + 200, t) for i, t in enumerate(
        ["なだれや", "屋根からの", "落雪にも", "十分", "注意する", "ように", "強く", "呼", "びかけて", "いました"])]
    cues = lines.build(words, 26)
    assert len(cues) == 2 and not any(c.source.endswith("呼") for c in cues)


def test_clean_cues_removes_inventions_and_loops():
    texts = ["やあ", "ご視聴ありがとうございました", "♪", "はい", "はい", "はい", "はい", "あ" * 40, "ありがとう", "今日はいい天気ですね。"]
    out = asr.clean_cues([Cue(i, i + 1, t) for i, t in enumerate(texts)])
    assert [c.source for c in out] == ["やあ", "はい", "はい", "はい", "あああ…", "ありがとう"]


def test_transcribe_options_match_installed_library():
    fw = pytest.importorskip("faster_whisper")
    sig = inspect.signature(fw.WhisperModel.transcribe)
    sig.bind(None, "a.mkv", **asr.transcribe_options("ja", "ルフィ"))


def make_video(path, tracks):
    """tracks: [(dil, frekans)] ile kısa bir .mkv üretir."""
    import av
    import numpy as np
    with av.open(str(path), "w") as box:
        streams = []
        for lang, freq in tracks:
            st = box.add_stream("aac", rate=44100)
            st.metadata["language"] = lang
            streams.append((st, freq))
        for st, freq in streams:
            wave = (np.sin(2 * np.pi * freq * np.arange(88200) / 44100) * 0.5).astype(np.float32)
            for i in range(0, 88200 - 1023, 1024):
                frame = av.AudioFrame.from_ndarray(wave[None, i:i + 1024], format="fltp", layout="mono")
                frame.sample_rate, frame.pts = 44100, i
                box.mux(st.encode(frame))
            box.mux(st.encode(None))


def test_picks_and_reads_the_right_audio_track(tmp_path):
    import numpy as np
    make_video(tmp_path / "v.mkv", [("eng", 300), ("jpn", 1000)])
    tracks = media.probe(str(tmp_path / "v.mkv"))
    track = media.pick_audio(tracks, "ja")
    assert track.language == "jpn" and media.pick_audio(tracks, "ko").language == "eng"
    audio = media.load_audio(str(tmp_path / "v.mkv"), track)
    assert audio.dtype == np.float32 and len(audio) == pytest.approx(32000, abs=1500)
    peak = np.argmax(np.abs(np.fft.rfft(audio))) * 16000 / len(audio)
    assert peak == pytest.approx(1000, abs=5)  # gerçekten Japonca parçanın sesi


@pytest.mark.parametrize("codec,ext", [("ass", "mkv"), ("srt", "mkv"), ("mov_text", "mp4")])
def test_embedded_subtitles(tmp_path, codec, ext):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg yok")
    subs.save(subs.Document([Cue(1000, 3000, "", "Merhaba, dünya\nikinci"), Cue(4000, 5000, "", "Son")]), tmp_path / "e.ass")
    out = tmp_path / f"v.{ext}"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=6", "-i", tmp_path / "e.ass",
                    "-c:a", "aac", "-c:s", codec, out], check=True)
    tracks = media.text_subtitles(media.probe(str(out)))
    doc = media.extract_subtitle(str(out), tracks[0])
    assert [(c.start, c.end, c.source) for c in doc.cues] == [(1000, 3000, "Merhaba, dünya\nikinci"), (4000, 5000, "Son")]


def test_transcribe_falls_back_to_cpu(monkeypatch):
    fw = pytest.importorskip("faster_whisper")
    import ctranslate2
    used = []

    class Model:
        def __init__(self, name, device, compute_type):
            used.append(device)
            if device == "cuda":
                raise RuntimeError("cublas64_12.dll not found")

        def transcribe(self, path, **kw):
            seg = NS(end=1.0, start=0.0, text="やあ", avg_logprob=-0.2,
                     words=[NS(start=0.0, end=1.0, word="やあ", probability=0.9)])
            return iter([seg]), NS(duration=2.0, language="ja")

    import numpy as np

    from yamasub import models
    monkeypatch.setattr(models, "ensure_model", lambda name, p, c: name)
    monkeypatch.setattr(media, "probe", lambda p: [media.Track(0, "audio", "jpn", "", "aac")])
    monkeypatch.setattr(media, "load_audio", lambda *a: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    monkeypatch.setattr(fw, "WhisperModel", Model)
    monkeypatch.setattr(voices, "listen", lambda *a: voices.Activity(np.ones(60), []))
    assert asr.transcribe("a", "m", "ja", "", lambda *_: None).cues[0].source == "やあ"
    assert used == ["cuda", "cpu"]
    with pytest.raises(subs.Cancelled):
        asr.transcribe("a", "m", "ja", "", lambda *_: None, lambda: True)


# --- ayarlar ---

def test_secrets_never_reach_settings_file(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(config, "_session", {})
    config.set_secret("llm_key", "cok-gizli")
    config.save(config.Settings(max_terms=3))
    assert config.load().max_terms == 3 and config.get_secret("llm_key") == "cok-gizli"
    assert "cok-gizli" not in config.config_path().read_text(encoding="utf-8")


def test_settings_and_keys_follow_the_new_name(tmp_path, monkeypatch, keychain):
    """1.5.0'da programın adı değişti: eski ayarlar, indirilen model ve anahtarlar kaybolmamalı."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(config, "_session", {})
    old = tmp_path / "AltyaziAsistani"
    (old / "modeller").mkdir(parents=True)
    (old / "modeller" / "model.bin").write_bytes(b"x")
    (old / "ayarlar.json").write_text('{"max_terms": 7}', encoding="utf-8")
    keychain["AltyaziAsistani", "llm_key"] = "eski"
    assert config.load().max_terms == 7 and config.get_secret("llm_key") == "eski"
    assert not old.exists() and (tmp_path / "YamaSub" / "modeller" / "model.bin").exists()
    assert keychain["YamaSub", "llm_key"] == "eski"
    config.set_secret("llm_key", "")  # yeni adla silinen anahtar eskisinden geri gelmez
    monkeypatch.setattr(config, "_session", {})
    assert config.get_secret("llm_key") == ""
    old.mkdir()  # eski sürüm yeniden açılırsa yeni ayarların üzerine yazılmaz
    assert config.load().max_terms == 7


# --- proje ve sözlük ---

def test_project_round_trip(tmp_path):
    from yamasub import project
    src = tmp_path / "a.ass"
    subs.save(subs.Document([Cue(0, 1000, "", "x")]), src)
    doc = subs.load(src)
    doc.cues[0].target = "çeviri"
    p = project.Project(doc, [Term("仲間", ["nakama"], chosen="nakama", status=MANUAL, counts={"nakama": 3})],
                        "Test", sources.Media(7, ["T"], [("Luffy", "ルフィ")]), str(src))
    project.save(p, tmp_path / "p.altyazi")
    q = project.load(tmp_path / "p.altyazi")
    assert (q.doc.cues, q.terms, q.title, q.media, q.path) == (doc.cues, p.terms, "Test", p.media, str(src))
    subs.save(q.doc, tmp_path / "b.ass")
    assert subs.load(tmp_path / "b.ass").cues[0].source == "çeviri"
    for bad in ("{}", "bozuk", '{"version": 99}', "[]"):
        (tmp_path / "x.altyazi").write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            project.load(tmp_path / "x.altyazi")


def test_glossary_files(tmp_path):
    from yamasub import glossary
    terms = [Term("仲間", ["nakama"], "nakama", "bağ", chosen="nakama", status=STRONG, counts={"nakama": 5})]
    glossary.export_csv(terms, tmp_path / "s.csv")
    back = glossary.import_csv(tmp_path / "s.csv")
    assert (back[0].source, back[0].chosen, back[0].note, back[0].status) == ("仲間", "nakama", "bağ", MANUAL)
    (tmp_path / "k.json").write_text("bozuk", encoding="utf-8")
    store = glossary.Glossary(tmp_path / "k.json")
    store.update("a", "A", terms + [Term("x", ["y"], chosen="y", status=WEAK)])
    assert [t.source for t in glossary.Glossary(tmp_path / "k.json").terms("a")] == ["仲間"]
    store.remove("a", "仲間")
    assert glossary.Glossary(tmp_path / "k.json").terms("a") == []


def test_process_file_writes_next_to_source(tmp_path):
    subs.save(subs.Document([Cue(0, 2000, "", "仲間 1"), Cue(2000, 4000, "", "仲間 2")]), tmp_path / "b1.srt")
    out, doc, ev = pipeline.process_file(tmp_path / "b1.srt", "", config.Settings(use_x=False, min_mentions=1),
                                         LLM("u", "m", "k", FakeHTTP(translator)), "", None, lambda *_: None,
                                         lambda: False)
    assert out == tmp_path / "b1.tr.srt"
    assert [c.source for c in subs.load(out).cues] == ["yoldaş 0", "yoldaş 1"]


def test_name_hints_are_opt_in(tmp_path, monkeypatch):
    """Ölçüm: ipucu bazı modellerde sessizliğe uydurma ad ekledi, bu yüzden varsayılan kapalı."""
    got = []
    monkeypatch.setattr(asr, "transcribe", lambda path, model, lang, hints, *a: got.append(hints) or subs.Document())
    m = sources.Media(1, ["T"], [("Luffy", "ルフィ")])
    for on in (False, True):
        pipeline.open_document(tmp_path / "a.mkv", config.Settings(name_hints=on), "T", m, lambda *_: None, lambda: False)
    assert got == ["", "ルフィ"]
