"""Yoğun modeller (503) arasında dönüş: beklemeden sıradakine geçer, dinlenen iyi modele geri döner."""
import pytest
import requests
from test_core import CUES, NAKAMA, FakeHTTP, Reply, chat, translator

from altyazi import config, evaluate
from altyazi import llm as module
from altyazi.llm import LLM, LLMError

STRONG, WEAK = ["a", "b"], ["c-lite"]


class Servers:
    """down: model -> o modelin yoğun olduğu (başlangıç, bitiş) saniyeleri. Her istek 2 sn sürer."""

    def __init__(self, down=None, errors=None, spares=("b", "c-lite"), **kw):
        self.now, self.down, self.errors, self.asked, self.notes = 0.0, down or {}, errors or {}, [], []
        self.llm = LLM("http://x", "a", "k", FakeHTTP(self.serve), self.sleep, spares, clock=lambda: self.now, **kw)
        self.llm.on_wait = self.notes.append

    def sleep(self, seconds):
        self.now += seconds

    def serve(self, url, kw):
        model = kw["json"]["model"]
        self.asked.append(model)
        self.now += 2
        error = self.errors.get(model)
        if isinstance(error, Exception):
            raise error
        start, end = self.down.get(model, (0, 0))
        if error or start <= self.now < end:
            return Reply(error or 503)
        return chat({"model": model})

    def ask(self):
        return self.llm.json("s", "u")["model"]


@pytest.fixture(autouse=True)
def no_jitter(monkeypatch):
    monkeypatch.setattr(module.random, "uniform", lambda a, b: 1.0)


def test_busy_model_is_skipped_at_once_and_used_again_when_it_recovers():
    s = Servers({"a": (0, 60)})
    assert s.ask() == "b" and s.now == 4  # hiç beklenmedi
    assert s.notes == ["a: şu an çok yoğun (503). b deneniyor…"]
    answers = [s.ask() for _ in range(70)]
    assert answers[0] == "b" and answers[-1] == "a"  # asıl model düzelince geri döner
    assert s.asked.count("a") - answers.count("a") <= 4  # bu arada boşuna çok istek harcamaz


def test_short_overload_waits_instead_of_using_a_weaker_model():
    s = Servers({"a": (0, 10), "b": (0, 10)})
    assert s.ask() in STRONG and "c-lite" not in s.asked and s.now < 20


def test_long_overload_falls_back_to_the_weaker_model():
    s = Servers({"a": (0, 9999), "b": (0, 9999)})
    assert s.ask() == "c-lite" and s.now < 90
    assert s.ask() == "c-lite" and s.now < 100  # sonraki istek yeniden sıra beklemez


def test_everything_busy_is_waited_out_then_reported():
    down = {m: (0, 400) for m in STRONG + WEAK}
    assert Servers(down).ask()  # 7 dakikalık kesinti işi bitirmez
    s = Servers({m: (0, 99999) for m in STRONG + WEAK})
    with pytest.raises(LLMError) as error:
        s.ask()
    assert "• a: şu an çok yoğun (503)\n• b: şu an çok yoğun (503)\n• c-lite" in str(error.value)
    assert 600 < s.now < 1200 and len(s.asked) < 40


def test_random_outages_never_stop_a_long_job():
    """Gerçekçi gün: modellerin her biri zamanın %60'ında yoğun. 60 istek de tamamlanmalı."""
    import random
    rng = random.Random(3)
    s = Servers()
    phase = {m: rng.randrange(300) for m in STRONG + WEAK}
    s.serve_ok = s.serve

    def serve(url, kw):
        m = kw["json"]["model"]
        s.asked.append(m)
        s.now += 6
        return Reply(503) if (s.now + phase[m]) % 300 < 180 else chat({"model": m})
    s.llm.http = FakeHTTP(serve)
    answers = [s.ask() for _ in range(60)]
    assert len(answers) == 60 and sum(m in STRONG for m in answers) > 30


def test_timeout_and_unknown_spare():
    assert Servers(errors={"a": requests.ReadTimeout()}).ask() == "b"
    s = Servers(errors={"a": 503, "b": 404})
    assert [s.ask(), s.ask()] == ["c-lite"] * 2 and s.asked.count("b") == 1  # olmayan model bir daha denenmez


def test_no_internet_is_reported_soon():
    s = Servers(errors=dict.fromkeys(STRONG + WEAK, requests.ConnectionError()))
    with pytest.raises(LLMError, match="bağlantı kurulamadı"):
        s.ask()
    assert s.now < 150


def test_wrong_main_model_or_key_is_reported_not_hidden():
    for code, text in ((404, "'a' modeli bulunamadı"), (401, "API key")):
        with pytest.raises(LLMError, match=text):
            Servers(errors={"a": code}).ask()


def test_second_provider_uses_its_own_address_and_key():
    seen = []

    def handler(url, kw):
        seen.append((url.split("/")[2], kw["json"]["model"], kw["headers"]["Authorization"]))
        return chat({"ok": 1}) if "yedek" in url else Reply(503)
    clock = [0.0]
    llm = LLM("https://asil/v1", "a", "k1", FakeHTTP(handler), lambda s: clock.__setitem__(0, clock[0] + s), [],
              extra=[("https://yedek/api/v1/", "g:free", "k2")], clock=lambda: clock[0])
    assert llm.json("s", "u") == {"ok": 1} and seen[-1] == ("yedek", "g:free", "Bearer k2")
    assert {s[2] for s in seen[:-1]} == {"Bearer k1"}


def test_second_provider_needs_a_key_unless_local(monkeypatch):
    s = config.Settings(backup_url="https://openrouter.ai/api/v1", backup_model="g:free")
    monkeypatch.setattr(config, "get_secret", lambda name: "")
    assert config.llm_options(s)["extra"] == []
    s.backup_url = "http://localhost:11434/v1"
    assert config.llm_options(s)["extra"] == [("http://localhost:11434/v1", "g:free", "")]


def test_model_without_json_mode_or_system_role():
    """Gemma gibi modeller bu iki ayarı 400 ile reddedebilir. Öteki modellerin ayarı bozulmamalı."""
    bodies = []

    def handler(url, kw):
        body = kw["json"]
        bodies.append(body)
        if body["model"] == "a":
            return Reply(503)
        if "response_format" in body or body["messages"][0]["role"] == "system":
            return Reply(400, {"error": {"message": "Developer instruction is not enabled"}})
        return Reply(body={"choices": [{"message": {"content": "İşte sonuç:\n```json\n{\"ok\": 1}\n```"}}]})
    clock = [0.0]
    llm = LLM("u", "a", "k", FakeHTTP(handler), lambda s: clock.__setitem__(0, clock[0] + s), ["gemma-4-31b-it"],
              clock=lambda: clock[0])
    assert llm.json("KURAL", "VERİ") == {"ok": 1}
    assert bodies[-1]["messages"] == [{"role": "user", "content": "KURAL\n\nVERİ"}]
    assert llm.routes[0].json_mode and not llm.routes[1].json_mode


def test_weak_models_are_recognised():
    names = ["x"] + config.Settings().fallbacks() + ["gpt-5-mini"]
    weak = {r.model: r.weak for r in LLM("u", names[0], "k", fallbacks=names[1:]).routes}
    assert [m for m, w in weak.items() if w] == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemma-4-31b-it",
                                                 "gpt-5-mini"]


def test_comparison_never_mixes_models():
    """Rapordaki iki çeviri aynı modelle yapılmalı: ilk yanıttan sonra model değişmez."""
    calls, clock = [], [0.0]

    def handler(url, kw):
        calls.append(kw["json"]["model"])
        return translator(url, kw) if len(calls) <= 3 else Reply(503)
    llm = LLM("u", "a", "k", FakeHTTP(handler), lambda s: clock.__setitem__(0, clock[0] + s), ["b"],
              clock=lambda: clock[0])
    with pytest.raises(LLMError):
        evaluate.compare(llm, CUES, NAKAMA, None, "t", lambda *_: None, lambda: False)
    assert set(calls) == {"a"}
