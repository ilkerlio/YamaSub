"""Ücretsiz katman sınırları: Google'ın 429 yanıtları ve istek tasarrufu, sahte bir Gemini ile denenir."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from test_core import FakeHTTP, Reply, chat

from altyazi import asr, cli, config, pipeline, project, subs, translate
from altyazi.llm import LLM, LLMError, QuotaError, next_reset
from altyazi.subs import Cancelled, Cue
from altyazi.terms import Term

URL = "https://generativelanguage.googleapis.com/v1beta/openai"
METRIC = "generativelanguage.googleapis.com/generate_content_free_tier_requests"


def quota_body(window, limit, model, retry="29.01s"):
    """Gemini'nin OpenAI uyumlu adresi hatayı tek elemanlı bir listeye sarar."""
    return [{"error": {
        "code": 429, "status": "RESOURCE_EXHAUSTED",
        "message": "You exceeded your current quota, please check your plan and billing details.\n* Quota exceeded for "
                   f"metric: {METRIC}, limit: {limit}, model: {model}\nPlease retry in {retry}.",
        "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                {"quotaMetric": METRIC, "quotaId": f"GenerateRequestsPer{window}PerProjectPerModel-FreeTier",
                 "quotaDimensions": {"location": "global", "model": model}, "quotaValue": str(limit)}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "29s"}]}}]


class FakeGemini(FakeHTTP):
    """Model başına dakikalık ve günlük sınırı olan sunucu. Saat, bekleme ve isteklerle ilerler."""

    def __init__(self, limits, used=None, latency=15, answer=None):
        super().__init__(self.serve)
        self.limits, self.latency, self.now = limits, latency, 0.0
        self.log = {m: [-9999.0] * (used or {}).get(m, 0) for m in limits}
        self.answer = answer or (lambda req: chat({"lines": [{"id": l["id"], "text": "nakama"} for l in req["lines"]]}))

    def sleep(self, seconds):
        self.now += seconds

    def serve(self, url, kw):
        model = kw["json"]["model"]
        per_minute, per_day = self.limits[model]
        if len(self.log[model]) >= per_day:
            return Reply(429, quota_body("Day", per_day, model))
        recent = [t for t in self.log[model] if self.now - t < 60]
        if len(recent) >= per_minute:
            return Reply(429, quota_body("Minute", per_minute, model, f"{60 - self.now + recent[0]:.2f}s"))
        self.log[model].append(self.now)
        self.now += self.latency
        return self.answer(json.loads(kw["json"]["messages"][1]["content"]))

    def llm(self, *models, **kw):
        llm = LLM(URL, models[0], "k", self, self.sleep, models[1:], clock=lambda: self.now, **kw)
        llm.notes = []
        llm.on_wait = llm.notes.append
        return llm


FREE = {"flash": (5, 20), "flash2": (5, 20), "lite": (10, 500)}


def test_spent_daily_quota_switches_without_waiting():
    """Google günlük hak bitince de "29 sn sonra dene" der, buna inanıp beklememeli."""
    server = FakeGemini(FREE, {"flash": 20})
    llm = server.llm("flash", "lite", batch=120)
    llm.json("s", '{"lines": []}')
    assert llm.model == "lite" and server.now == server.latency  # hiç beklenmedi
    assert llm.notes == ["flash: günlük istek hakkı doldu (20 istek). lite deneniyor…"]


def test_minute_limit_rotates_between_the_good_models():
    server = FakeGemini(FREE, latency=1)
    llm = server.llm("flash", "flash2", "lite")
    for _ in range(9):
        llm.json("s", '{"lines": []}')
    assert (len(server.log["flash"]), len(server.log["flash2"]), len(server.log["lite"])) == (5, 4, 0)
    assert server.now == 9 and "dakikalık sınır doldu" in llm.notes[0]  # hiç beklenmedi


def test_minute_limit_of_a_single_model_waits_as_long_as_google_says():
    server = FakeGemini(FREE, latency=1)
    llm = server.llm("flash")
    for _ in range(7):
        llm.json("s", '{"lines": []}')
    assert len(server.log["flash"]) == 7 and 55 < server.now < 80


def test_everything_spent_fails_at_once_and_says_when_to_return():
    server = FakeGemini(FREE, {"flash": 20, "flash2": 20, "lite": 500})
    with pytest.raises(QuotaError) as error:
        server.llm("flash", "flash2", "lite").json("s", "u")
    text = str(error.value)
    assert text.startswith("Hiçbir model yanıt vermedi. Günlük hakların yenilenme saati: ")
    assert server.now == 0 and "• flash: günlük istek hakkı doldu (20 istek)" in text
    assert "• lite: günlük istek hakkı doldu (500 istek)" in text


@pytest.mark.parametrize("body,expected", [
    (quota_body("Day", 0, "a"), "ücretsiz katmanında kapalı"),
    ([{"error": {"message": f"Quota exceeded for metric: {METRIC}, limit: 20\nPlease retry in 12h41m46.33s."}}],
     "günlük istek hakkı doldu (20 istek)"),
    ({"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}, "kredisi bitmiş"),
])
def test_hopeless_limits_are_not_retried(body, expected):
    http = FakeHTTP(lambda *_: Reply(429, body))
    with pytest.raises(LLMError, match=expected.replace("(", r"\(").replace(")", r"\)")):
        LLM(URL, "a", "k", http).json("s", "u")
    assert len(http.calls) == 1


@pytest.mark.parametrize("body", [{}, [], [{"error": "düz metin"}], {"error": {"message": "Please retry in 549.2ms."}}])
def test_unclear_limit_is_treated_as_temporary(body):
    waits = []
    http = FakeHTTP([Reply(429, body), chat({"a": 1})])
    assert LLM(URL, "a", "k", http, waits.append).json("s", "u") == {"a": 1} and 8 <= sum(waits) < 11


@pytest.mark.parametrize("local,expected", [
    ("2026-12-22T17:05", "yarın 11:00"), ("2026-12-23T09:00", "bugün 11:00"), ("2026-07-01T09:30", "bugün 10:00"),
])
def test_reset_time_in_turkey(local, expected):
    assert next_reset(datetime.fromisoformat(local).replace(tzinfo=ZoneInfo("Europe/Istanbul"))) == expected


# --- istek tasarrufu ---

EPISODE = [Cue(i * 4000, i * 4000 + 3500, f"仲間 {i}") for i in range(350)]
TERMS = [Term("仲間", ["nakama"], chosen="nakama")]


def clumsy(req):
    """Gerçekçi LLM: uzun parçada birkaç satır atlar, bazılarında terimi unutur."""
    lines = [{"id": l["id"], "text": "dost" if l["id"] % 9 == 0 and "problems" not in l else "nakama"}
             for l in req["lines"] if l["id"] % 100 != 7 or len(req["lines"]) < 60]
    return chat({"lines": lines})


def run(server, llm, **kw):
    return translate.translate(llm, EPISODE, TERMS, None, "t", lambda *_: None, **kw)


def test_one_episode_fits_the_free_daily_quota_several_times():
    counts = {}
    for batch in (40, 120):  # 40: 1.1.0 ve öncesi
        server = FakeGemini({"flash": (5, 999)}, answer=clumsy)
        llm = server.llm("flash", batch=batch)
        out = run(server, llm)
        assert len(out) == 350 and set(out.values()) == {"nakama"}
        counts[batch] = llm.requests
    assert counts == {40: 10, 120: 5}  # terim araştırması ikisinde de bir istek daha ekler


def test_received_lines_survive_when_the_quota_ends_mid_job():
    server, got = FakeGemini({"flash": (5, 20)}, {"flash": 18}), {}
    with pytest.raises(LLMError, match="günlük"):
        run(server, server.llm("flash"), on_batch=got.update)
    assert len(got) == 240


def test_unfinished_polish_does_not_fail_a_finished_translation():
    server = FakeGemini({"flash": (5, 20)}, {"flash": 17}, answer=lambda req: chat(
        {"lines": [{"id": l["id"], "text": "dost"} for l in req["lines"]]}))
    llm = server.llm("flash")
    assert len(run(server, llm)) == 350 and "Düzeltme turu yapılamadı" in llm.warning


def test_cut_off_answers_shrink_the_batch():
    """Yanıt uzunluk sınırına takılıp yarıda kesilirse parça küçülür, iş yine tamamlanır."""
    def answer(req):
        if len(req["lines"]) > 60:
            return Reply(body={"choices": [{"message": {"content": '{"lines": [{"id": 0, "te'}}]})
        return chat({"lines": [{"id": l["id"], "text": "nakama"} for l in req["lines"]]})
    server = FakeGemini({"flash": (99, 999)}, answer=answer)
    assert len(run(server, server.llm("flash"))) == 350


def test_settings_from_the_previous_version_get_the_longer_fallback_list(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    config.save(config.Settings(fallback_models="gemini-3.6-flash, gemini-3.5-flash-lite", llm_model="benimki"))
    assert config.load().fallbacks()[-1] == "gemma-4-31b-it" and config.load().llm_model == "benimki"
    config.save(config.Settings(fallback_models=""))
    assert config.load().fallbacks() == []


# --- yarıda kalan bölüm ---

def answer(req):
    """Terim araştırmasına, çeviriye ve düzeltmeye yanıt verir. Çeviride her 9. satırda terimi unutur."""
    if "subtitle" in req:
        return chat({"terms": [{"source": "仲間", "variants": ["nakama", "yoldaş"], "suggested": "nakama"}]})
    return chat({"lines": [{"id": l["id"], "text": "dost" if l["id"] % 9 == 0 and "problems" not in l else "nakama"}
                           for l in req["lines"]]})


@pytest.fixture
def heard(monkeypatch):
    """Ses tanıma yerine geçer, kaç kez çalıştığını sayar."""
    calls = []
    monkeypatch.setattr(asr, "transcribe", lambda path, *a: calls.append(path) or subs.Document([Cue(**vars(c)) for c in EPISODE]))
    monkeypatch.setattr(pipeline.media_file, "probe", lambda path: [])
    monkeypatch.setattr(pipeline.media_file, "text_subtitles", lambda tracks: [])
    return calls


OFFLINE = dict(use_x=False, use_anilist=False, use_forums=False, honorifics=False)


def process(path, llm, cancelled=lambda: False):
    return pipeline.process_file(path, "Örnek", config.Settings(**OFFLINE), llm, "", None, lambda *_: None, cancelled)


def test_interrupted_episode_continues_where_it_stopped(tmp_path, heard):
    video, draft = tmp_path / "b1.mkv", tmp_path / "b1.yarim.altyazi"
    video.touch()
    with pytest.raises(QuotaError):  # 3 istek hakkı: terimler ve ilk iki parça
        process(video, FakeGemini({"flash": (5, 20)}, {"flash": 17}, answer=answer).llm("flash"))
    assert sum(bool(c.target) for c in project.load(draft).doc.cues) == 240 and not (tmp_path / "b1.tr.srt").exists()

    llm = FakeGemini({"flash": (5, 20)}, answer=answer).llm("flash")
    out, doc, ev = process(video, llm)
    assert len(heard) == 1 and llm.requests == 2  # ses yeniden dinlenmedi: kalan 110 satır ve düzeltme turu
    assert {c.source for c in subs.load(out).cues} == {"nakama"} and [t.chosen for t in ev.terms] == ["nakama"]
    assert not draft.exists()


def test_stopping_during_the_last_check_loses_nothing(tmp_path, heard):
    video, llm = tmp_path / "b1.mkv", FakeGemini({"flash": (5, 20)}, answer=answer).llm("flash")
    with pytest.raises(Cancelled):
        process(video, llm, cancelled=lambda: llm.requests == 4)
    assert process(video, llm)[0].exists() and llm.requests == 5 and len(heard) == 1


def test_command_line_stops_at_the_quota_and_continues_next_day(tmp_path, heard, monkeypatch, capsys):
    monkeypatch.setenv("APPDATA", str(tmp_path / "ayar"))
    monkeypatch.setattr(config, "get_secret", lambda name: "k" if name == "llm_key" else "")
    config.save(config.Settings(**OFFLINE, llm_model="flash", fallback_models=""))
    files = [str(tmp_path / f"b{n}.mkv") for n in (1, 2, 3)]
    server = FakeGemini({"flash": (5, 20)}, {"flash": 13}, answer=answer)  # 7 istek: bir buçuk bölüm
    monkeypatch.setattr(cli, "LLM", lambda *a, **kw: LLM(*a, http=server, sleep=server.sleep, **kw))
    assert cli.main(["cevir", *files, "--anime", "Örnek"]) == 1
    text = capsys.readouterr().out
    assert heard == files[:2] and "YARIDA KALDI" in text and "b3" not in text  # üçüncü bölüm boşuna dinlenmedi
    server.log["flash"].clear()
    assert cli.main(["cevir", *files, "--anime", "Örnek"]) == 0
    assert heard == files and "zaten çevrilmiş: b1.mkv" in capsys.readouterr().out
    assert sorted(p.name for p in tmp_path.glob("b*")) == ["b1.tr.ass", "b2.tr.ass", "b3.tr.ass"]
